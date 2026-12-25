"""单一启动条件下四种做法的配对计分，未完批次也检查双方已发票的等待。"""

import re
from pathlib import Path

from experiments.linyi_guarded import score as guarded
from experiments.linyi_signal import score as signal


METHODS = ("R", "T", "P", "F")
PRIMARY = ("R_T", "R_P", "R_F", "T_F", "P_F", "T_P")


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
    start = len(exports["tickets"])
    guarded._pair(groups, table, name, summary, exports)
    # 逐票表对单边未发保留空差值，双方已发时包括未完批。配对统计表仅含共同完整批。
    delays = {"all": 0, "clean": 0}
    for ticket in exports["tickets"][start:]:
        saved = ticket["wait_saved_s"]
        if saved is not None and saved < 0:
            delays["all"] += 1
            if ticket["clean"]:
                delays["clean"] += 1
    for mode, count in delays.items():
        gate = summary[mode]["gates"][name]
        gate.update(both_sent_later=count, strict_service_passed=gate["stricter_passed"] and count == 0)


def analyze(groups, folder: Path):
    """计分一个启动条件下已对齐的公开票序。来源、动作与装箱可行性由回放方另核。"""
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
        strict_service_rule="strict_service_passed 要求 stricter_passed 且当前窗口双方已发票中多等的票数 both_sent_later 为零，含未完批。",
        trip_rule="stable_trip_savings 将净车次与等待要求改为严格节车和等待不增，仍须履约、保护与留一均通过。",
        timing_rule="逐票按实际离场差计推迟，恰好四小时单列。later_one_slot 按班次序号差一计数。",
        external_checks="面板覆盖、动作差异、装箱与真实发运约束另核。计分通过不能单独说明增量贡献。")
    exports = dict(combinations=list(signal._ledger(groups, table)), service=[], paired=[], tickets=[], leave_out=[])
    for mode in ("all", "clean"):
        rows = [r for r in exports["combinations"] if mode == "all" or r["clean"]]
        summary[mode] = dict(service_by_method=_arm_totals(rows), service={}, pairs={}, gates={})
    for name in PRIMARY:
        _pair(groups, table, name, summary, exports)
    return guarded._export(folder, summary, exports)
