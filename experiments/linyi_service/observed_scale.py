"""账后并列登记车批和 CHECK 发运车次的规模。不建立历史票车关联。"""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from statistics import median

from . import historical_check, history
from .archive import DESIGN
from .recount import _amount, _fields, _index, _need


GOAL = DESIGN["pricing"]["goalFen"]
MIN_N = 3
REGISTERED = dict(total_freight_fen="总运费", freight_fen="运费",
                  fee_fen="车费合计", registered_margin_fen="单车毛利")


def _typical(rows, columns):
    result = {}
    for name, field in columns.items():
        values = [Decimal(row[field]) for row in rows if row[field] is not None]
        value = None
        if len(values) >= MIN_N:
            mid = median(values).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            value = int(mid) if mid == int(mid) else float(mid)
        result[name] = dict(n=len(values), unknown=len(rows) - len(values), median=value)
    return result


def _history(cars, stops):
    # Count across both complete exports before any time, point, price or margin selection.
    counts = Counter(r["task"] for r in cars if not history._blank(r["task"]))
    prior = [r for r in cars if history._prior(r)]
    priced = [r for r in prior if r["车费合计"] is not None]
    columns = {k: k for k in history.LOAD} | REGISTERED
    groups = {}
    for prefix, pool in (("", priced), ("matched_", [r for r in priced if r["stop"] in stops])):
        for suffix, sample in (("", pool), ("_unique_task", [r for r in pool if counts[r["task"]] == 1])):
            status = [(r, tuple(historical_check._margins(r).values())) for r in sample]
            complete = [(r, values) for r, values in status if None not in values]
            passed = [r for r, values in complete if min(values) >= GOAL]
            key = prefix + "prior_priced" + suffix
            for tag, rows in ((key, sample), (key + "_all_pass", passed)):
                groups[tag] = dict(n=len(rows), missing_task=sum(history._blank(r["task"]) for r in rows),
                                   multi_task_batches=sum(counts[r["task"]] > 1 for r in rows),
                                   registered_17_5=sum(r["length"] == "17.5" for r in rows),
                                   typical=_typical(rows, columns))
            groups[key].update(three_known=len(complete), three_unknown=len(sample) - len(complete),
                               three_pass=len(passed))
    return dict(all_batches=len(cars), prior=len(prior), prior_unpriced=len(prior) - len(priced),
                departure_unknown=sum(r["departed"] is None for r in cars),
                tasks=historical_check._task_summary(cars), **groups)


def _check(cohort, arm):
    _fields(arm, id="CHECK", branch="check", mix=True)
    orders, trips, source = _index(arm["orders"]), _index(arm["trips"]), _index(cohort)
    _need(trips and orders.keys() == source.keys(), "CHECK 样本不符或车次为空")
    for key, row in orders.items():
        _fields(row, **{k: source[key][k] for k in ("stop", "pieces", "weightG", "declaredMm3")})
    loaded, rows = set(), []
    for key, trip in trips.items():
        ids = trip["orders"]
        _need(ids and len(set(ids)) == len(ids) and set(ids) <= orders.keys() and loaded.isdisjoint(ids),
              "CHECK 清单重复、缺票或为空")
        loaded.update(ids)
        bills = [orders[k] for k in ids]
        _need(all(b["trip"] == key and b["exit"] is not None and b["stop"] == trip["stop"]
                  and b["side"] in ("A", "B") for b in bills), "CHECK 发运归属冲突")
        amounts = []
        for side in ("A", "B"):
            part = [b for b in bills if b["side"] == side]
            account = trip["account"][side]
            _need((account is None) == (not part), "CHECK 分源账户不符")
            if not part:
                continue
            net = sum(_amount(b["netFreightFen"]) for b in part)
            _fields(account, n=len(part), netFreightFen=net)
            amounts.append(net)
        grams = sum(_amount(b["weightG"], 1) for b in bills)
        volume = sum(_amount(b["declaredMm3"], 1) for b in bills)
        _fields(trip, declaredMm3=volume, grossG=grams + _amount(trip["tareG"]))
        rows.append(dict(tickets=len(bills), pieces=sum(_amount(b["pieces"], 1) for b in bills),
                         kg=Decimal(grams) / 1000, m3=Decimal(volume) / 10**9, net_freight_fen=sum(amounts)))
    _need(loaded == {k for k, b in orders.items() if b["exit"] is not None}, "CHECK 发运清单不完整")
    _fields(arm["summary"], n=len(orders), trips=len(trips), shipped=len(loaded))
    return dict(n=len(rows), cohort=len(orders), shipped=len(loaded), excluded=len(orders) - len(loaded),
                typical=_typical(rows, {k: k for k in (*history.LOAD, "net_freight_fen")}),
                net_at_goal_before_cost=sum(r["net_freight_fen"] >= GOAL for r in rows),
                actual_fee_fen=None, actual_margin_fen=None)


def analyze(pin, cohort, arm, vehicle):
    """Return only publishable aggregates. The caller attests the sealed CHECK ledger."""
    _need(vehicle["mm"][0] == 17500 and all(type(vehicle[k]) is int and vehicle[k] > 0
          for k in ("limit_mm3", "payload_g")), "须使用冻结的 17.5 米车型限值")

    def scale(alias, path, expected=None, origin="derived"):
        return pin("scale_" + alias.removeprefix("inc_"), path, expected, origin)

    inventory, hashes, _, points = history._identity(scale, cohort)
    cars = history._cars(scale, inventory, hashes, points)
    stops = {b["stop"] for b in cohort if b["stop"] is not None}
    scope = dict(
        cutoff_local=history.PRIOR_CUTOFF.isoformat(), timezone="Asia/Shanghai", goal_fen=GOAL,
        median_min_n=MIN_N, historical_amount_fields=REGISTERED, tests=historical_check.AMOUNT_FIELDS,
        groups="prior 仅按登记发车严格早于截点选取，priced 要求车费合计有值，含零。"
               "matched 为到达部门映射命中当日样本目的点。all_pass 要求三项均已知且逐项达到目标。"
               "各组可重叠。unique_task 要求任务号非空且在 F09、F10 合并全表仅出现一次，"
               "multi_task_batches 按涉及重复任务的批次数计。未分摊、合并或补齐车费。",
        scale="历史按批取登记总单数、装车件数、重量及体积。CHECK 仅按正常发运车次汇总票、件、"
              "票面重量、申报体积和两方票面净运费，排除新增载具自重及移交票。单位为票、件、千克、"
              "立方米、分。各列只用非空值，中位数四舍五入至三位小数，少于三项不披露。",
        boundary="CHECK 整车净运费未扣车费和人工，内部收付抵销。车费非负且购位方须保留正贡献时，"
                 "整车净运费达到目标仅为经营方达标的必要条件。历史运费列与票面净运费口径未证实可比。"
                 "登记批次、任务号均不能认定为实际车辆。同点不能确认同票、同车、同合同或当时报价。"
                 "仅描述规模，无法据此确定真实利润或因果关系。",
    )
    return dict(scope=scope, history=_history(cars, stops), check=_check(cohort, arm))
