"""只读核验 2025 开发集的关联批次，输出匿名批数与载量合计。"""
from collections import Counter, defaultdict
from decimal import Decimal

from experiments.linyi_calibration import history
from experiments.linyi_cargo_evidence import linked_timing as timing, trip_scope as trips
from experiments.linyi_continuous.fleet import MODELS
from experiments.linyi_v21.inputs import check


FIELDS = ("waybills", "pieces", "kg", "m3")


def _limits(name):
    length, width, height, _, _, kg, nominal = MODELS[name]
    return kg, min(Decimal(nominal), Decimal(length * width * height) / 10**9)


def _amounts(sample, registered):
    pieces, kg, m3, waybills = registered
    totals = (waybills, pieces, kg, m3)
    columns = ([len(sample)], *zip(*sample, strict=True))
    for field, column, total in zip(FIELDS, columns, totals, strict=True):
        values = (*column, total)
        check(all(v is not None and v >= 0 for v in values), "载量缺失或为负")
        if field in ("pieces", "waybills"):
            check(all(v == int(v) for v in values), "票件数须为整数")
        linked = sum(column)
        check(linked <= total, "单批关联载量超登记总量")
        yield field, linked, total


def _balance(linked, registered, unlinked):
    check(linked + unlinked == registered, "汇总载量不守恒")

    def number(v):
        return int(v) if int(v) == v else float(v)

    return dict(registered=number(registered), linked=number(linked), unlinked=number(unlinked),
                linked_share=float(linked / registered) if registered else None,
                unlinked_share=float(unlinked / registered) if registered else None)


def _clocks(sample, departed):
    # 任何一票明确违反即为失败。其余票缺失时，不能把该批计为通过。
    ordered, within = True, True
    for ticket in sample:
        inbound, loaded = ticket.inbound, ticket.loaded
        available = [v for v in (inbound, loaded, departed) if v is not None]
        if available != sorted(available):
            ordered = False
        elif len(available) < 3 and ordered:
            ordered = None
        if inbound is None or departed is None:
            if within:
                within = None
        elif not timing.ZERO <= departed - inbound <= timing.THRESHOLD:
            within = False
    return ordered, within


def _step(rows, eligible, gate):
    """单项统计以全部关联批次为分母，逐层筛查只从上一层通过批次继续。"""
    passed = {i for i, row in enumerate(rows) if row[gate] is True}
    unknown = {i for i, row in enumerate(rows) if row[gate] is None}
    kept = eligible & passed
    return dict(all_batches=len(rows), all_pass=len(passed), all_unknown=len(unknown),
                all_fail=len(rows) - len(passed) - len(unknown), entered=len(eligible),
                passed=len(kept), unknown=len(eligible & unknown), failed=len(eligible - passed - unknown)), kept


def _aggregate(tickets, departures, loads, registered):
    matched = {d.row: d for d in departures if d.row in loads}
    check(matched.keys() == registered.keys() == loads.keys(), "时钟与载量批次不一致")
    by_key = defaultdict(list)
    for t in tickets:
        by_key[t.batch_key, t.destination].append(t)
    limits = {"13m": _limits("13米"), "17.5m": _limits("17.5米")}
    rows = []
    sums = defaultdict(Counter)
    for row, d in matched.items():
        sample = by_key[d.batch_key, d.destination]
        check(len(sample) == len(loads[row]) > 0, "单批时钟与载量票数不一致")
        transport, freight, reported, *cargo = map(trips._numeric, registered[row])
        for field, linked, total in _amounts(loads[row], cargo):
            sums[field].update(dict(linked=linked, registered=total, unlinked=total - linked))
        ordered, within = _clocks(sample, d.departed)
        difference = None if transport is None or freight is None else freight - transport
        flags = dict(reported=None if reported is None else reported >= trips.THRESHOLD,
                     difference=None if difference is None else difference >= trips.THRESHOLD,
                     ordered=ordered, within_48h=within)
        _, kg, m3, _ = cargo
        for name, (mass_limit, volume_limit) in limits.items():
            flags[name] = kg <= mass_limit and m3 <= volume_limit
            flags[name + "_heavy"] = kg > mass_limit
            flags[name + "_large"] = m3 > volume_limit
        rows.append(flags)

    funnel, capacity = {}, {}
    eligible = set(range(len(rows)))
    for gate in ("reported", "difference", "ordered", "within_48h"):
        funnel[gate], eligible = _step(rows, eligible, gate)
    for name, (kg, m3) in limits.items():
        stage, _ = _step(rows, eligible, name)
        capacity[name] = dict(**stage, limit_kg=kg, limit_m3=float(m3),
                              over_kg=sum(r[name + "_heavy"] for r in rows),
                              over_m3=sum(r[name + "_large"] for r in rows))
    timely = [r for r in rows if r["ordered"] and r["within_48h"]]
    return dict(loads={k: _balance(**v) for k, v in sums.items()}, funnel=funnel, capacity=capacity,
                ordered_and_within_48h=len(timely),
                timely_by_margin={k: dict(passed=sum(r[k] is True for r in timely),
                                          unknown=sum(r[k] is None for r in timely),
                                          failed=sum(r[k] is False for r in timely))
                                  for k in ("reported", "difference")})


def build():
    """只读取历史开发样本与封存汇总，不调用含跨年映射或保留集的入口。"""
    clock, batch, pins = history._archive()
    tickets, counts, departures, loads, registered = history._read(*history._inputs(pins), pins)
    times = timing._summarize(tickets, departures)
    totals = trips._summarize(loads, registered)
    check(clock["scope"] == batch["scope"] and counts == clock["cohort_waybills_by_source"]
          and all(clock[k] == v for k, v in times.items())
          and all(batch[k] == v for k, v in totals.items())
          and len(tickets) == batch["cohort_waybills"] == 1769
          and totals["linked_waybills"] == times["linkage"]["waybills"]["uniquely_linked_same_destination"] == 928
          and totals["linked_f08_batches"] == times["linkage"]["linked_f08_batches"] == 51,
          "历史关联与封存汇总不一致")
    result = _aggregate(tickets, departures, loads, registered)
    money = history._money(totals["money"], registered)
    check(result["funnel"]["difference"]["passed"] == money["at_or_above_threshold_common_batches"]["both_ge"]
          and result["funnel"]["reported"]["passed"] == money["reported_ge"]
          and result["loads"]["waybills"]["linked"] == totals["linked_waybills"], "交叉汇总不符")
    return dict(**result, **dict(totals, money=money), scope=clock["scope"], cohort_waybills=len(tickets),
                archive_run=history.ARCHIVE.name, archive_sha256=pins["trip_manifest"],
                scan_to_exit_within_48h=None, verified_joint_rate=None,
                method=dict(
                    load="按唯一批次且同站匹配。各份额均以关联批次登记合计为分母。差额为未关联登记载量，不能视作可售余舱。",
                    funnel="单项按全部关联批次计，逐层按 P 单车毛利、O 实际运费减 N 运输费合计各至少 3000 元、"
                           "全部关联票入库≤装车≤发车、入库至发车在 0 至 48 小时内（含两端）依次筛查。缺值单列。",
                    capacity="两个全厢研究车型平行筛查登记批次重方，限容取标称与内尺寸体积较小值。超重、超方可重叠。",
                    limit="登记时刻不能核实扫描至离场。未关联票时效、实车、三维装入与最终结算未知，"
                          "不可按样本分摊整批毛利或据此推算整车联合达标率。"))
