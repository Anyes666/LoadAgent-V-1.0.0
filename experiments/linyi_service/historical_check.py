"""Static batch-level amount and nominal load comparisons for LY-SVC-1.0."""

from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations

from . import history


MARGINS = ("total_freight_less_fee", "freight_less_fee", "registered_margin")
AMOUNT_FIELDS = dict(zip(MARGINS, ("总运费−车费合计", "运费−车费合计", "单车毛利")))


def _margins(row):
    fee = row["车费合计"]
    proxies = {key: row[col] - fee if fee is not None and row[col] is not None else None
               for key, col in zip(MARGINS[:2], ("总运费", "运费"))}
    return dict(proxies, registered_margin=row["单车毛利"])


def _amount_pairs(margins, goal):
    pairs = {}
    for left, right in combinations(MARGINS, 2):
        comparable = [(r[left], r[right]) for r in margins if r[left] is not None and r[right] is not None]
        flags = Counter((a >= goal, b >= goal) for a, b in comparable)
        pairs[left + "__" + right] = dict(
            n=len(comparable), both_pass=flags[True, True], left_only=flags[True, False],
            right_only=flags[False, True], neither_pass=flags[False, False],
            threshold_agree=flags[True, True] + flags[False, False],
            amount_equal=sum(a == b for a, b in comparable),
        )
    return pairs


def _amount_summary(margins, goal):
    fields = {}
    for key in MARGINS:
        known = [r[key] for r in margins if r[key] is not None]
        passes = sum(x >= goal for x in known)
        fields[key] = dict(n=len(known), pass_count=passes, below_count=len(known) - passes,
                           unknown=len(margins) - len(known))
    complete = [tuple(r[k] for k in MARGINS) for r in margins if all(r[k] is not None for k in MARGINS)]
    all_pass = sum(min(values) >= goal for values in complete)
    all_below = sum(max(values) < goal for values in complete)
    return dict(n=len(margins), amounts=fields, pairwise=_amount_pairs(margins, goal),
                all_three=dict(n=len(complete), unknown=len(margins) - len(complete), all_pass=all_pass,
                               all_below=all_below, mixed=len(complete) - all_pass - all_below,
                               threshold_agree=all_pass + all_below,
                               amount_equal=sum(min(values) == max(values) for values in complete)))


def _difference(value, limit):
    return None if value is None else value - limit


def _relation(difference):
    if difference is None:
        return "unknown"
    return "exceeds" if difference > 0 else "within"


def _axis_summary(differences):
    relations = Counter(map(_relation, differences))
    known = [x for x in differences if x is not None]
    excess = sum((max(x, 0) for x in known), Decimal(0))
    return dict(within=relations["within"], exceeds=relations["exceeds"], unknown=relations["unknown"],
                observed_excess_total=format(excess.normalize(), "f") if known else None)


def _nominal_summary(load, vehicle):
    counts = Counter()
    for volume, weight in load:
        relations = {_relation(volume), _relation(weight)}
        if "unknown" in relations:
            counts["any_quantity_unknown"] += 1
        if "exceeds" in relations:
            counts["either_exceeds"] += 1
        elif "unknown" in relations:
            counts["combined_unknown"] += 1
        else:
            counts["within_both"] += 1
    return dict(n=len(load), volume_limit_mm3=vehicle["limit_mm3"], payload_limit_g=vehicle["payload_g"],
                volume_m3=_axis_summary([v for v, _ in load]), weight_kg=_axis_summary([w for _, w in load]),
                within_both=counts["within_both"], either_exceeds=counts["either_exceeds"],
                combined_unknown=counts["combined_unknown"], any_quantity_unknown=counts["any_quantity_unknown"])


def _task_summary(cars):
    tasks = defaultdict(list)
    for row in cars:
        if not history._blank(row["task"]):
            tasks[row["task"]].append(row["车费合计"])
    multiple = [fees for fees in tasks.values() if len(fees) > 1]
    priced = [fees for fees in multiple if any(fee is not None for fee in fees)]
    return dict(with_task=sum(map(len, tasks.values())), distinct_tasks=len(tasks), multi_tasks=len(multiple),
                multi_batches=sum(map(len, multiple)),
                missing_fee_with_priced_sibling=sum(fee is None for fees in priced for fee in fees))


def dual_proxy(pin, cohort, vehicle, *, goal=300000):
    """Return anonymous aggregates and a controlled F09/F10 batch ledger."""
    if type(goal) is not int or goal <= 0:
        raise ValueError("历史比较目标须为正整数分")
    if (vehicle["mm"][0] != 17500 or any(type(vehicle[k]) is not int or vehicle[k] <= 0
                                         for k in ("limit_mm3", "payload_g"))):
        raise ValueError("历史量级检查须使用冻结的 17.5 米车型限值")

    def physical(alias, path, expected=None, origin="derived"):
        return pin("physical_" + alias.removeprefix("inc_"), path, expected, origin)

    inventory, hashes, _, points = history._identity(physical, cohort)
    cars = history._cars(physical, inventory, hashes, points)
    stops = {row["stop"] for row in cohort if row["stop"] is not None}
    volume_limit = Decimal(vehicle["limit_mm3"]) / 10**9
    weight_limit = Decimal(vehicle["payload_g"]) / 1000
    groups = {k: [] for k in ("all", "prior", "matched", "matched_prior", "registered_17_5",
                              "registered_17_5_prior", "other_length", "unknown_length")}
    private = {}
    load = []
    for row in cars:
        prior = None if row["departed"] is None else history._prior(row)
        matched = row["stop"] in stops
        same_length = None if row["length"] is None else row["length"] == "17.5"
        margins = _margins(row)
        for key, included in (("all", True), ("prior", prior), ("matched", matched),
                              ("matched_prior", matched and prior), ("registered_17_5", same_length),
                              ("registered_17_5_prior", same_length and prior),
                              ("other_length", same_length is False), ("unknown_length", same_length is None)):
            if included:
                groups[key].append(margins)
        volume_relation = weight_relation = None
        if same_length:
            volume = _difference(row["m3"], volume_limit)
            weight = _difference(row["kg"], weight_limit)
            load.append((volume, weight))
            volume_relation, weight_relation = _relation(volume), _relation(weight)
        private[row["batch"]] = dict(
            row=f"{row['source']}:{row['row']}", departed_before_cutoff=prior, registered_17_5=same_length,
            matched_point=matched, threshold={k: x >= goal if x is not None else None for k, x in margins.items()},
            volume_relation=volume_relation, weight_relation=weight_relation,
        )

    scope = dict(
        cutoff_local=history.PRIOR_CUTOFF.isoformat(), timezone="Asia/Shanghai", goal_fen=goal,
        amount_fields=AMOUNT_FIELDS, cohort_stop_count=len(stops),
        batch="以 F09/F10 登记批次为单位。同一任务可能涉及多个批次或共用一笔车费，"
              "每个比较只用本批已登记金额，保留缺失；无法确认实收、实付、费用归属和企业实际盈亏。",
        prior="prior 仅指有登记发车时间且严格早于研究日零时，同点为到达部门映射至本日样本有票的点。"
              "两项都无法确认当时已有报价。",
        amounts="金额单位为分，逐口径使用可比批次。pairwise 的 left/right 对应键中双下划线左右；"
                "amount_equal 为金额严格相等，threshold_agree 为达到同一阈值的判断一致。",
        nominal="仅对登记车长明确为 17.5 米的批次联合比较。相等计入上限内，分别以立方米和千克"
                "累加已知量超过名义上限的正差。缺失载量保持未知，若另一项已知超出仍计入任一项超出。"
                "登记车长和货量无法核实实际车型、核载、超载、余舱、几何装入或安全。",
    )
    public = dict(scope=scope, groups={k: _amount_summary(v, goal) for k, v in groups.items()},
                  nominal_17_5=_nominal_summary(load, vehicle), tasks=_task_summary(cars))
    return public, dict(batches=private)
