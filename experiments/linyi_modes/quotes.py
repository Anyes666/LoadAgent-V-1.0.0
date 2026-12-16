"""在已使用班车与给定账目上核算买卖双方的整数价格区间。"""

from collections import Counter

from experiments.linyi_calibration.billing import UNIT_DENOMINATORS, _total_fen


_UNITS_PER_TONNE = UNIT_DENOMINATORS["billable"]


def _paid_fen(units_by_count, rate_fen):
    return _total_fen(units_by_count.items(), _UNITS_PER_TONNE, (rate_fen, 1))


def _minimum_rate(units_by_count, target_fen):
    """返回逐票实付合计首次达到目标金额的非负整数单价。"""
    if target_fen == 0:
        return 0

    # 最大一票的未舍入费用达到目标额减半分时，单票已能收足目标额。
    twice_largest = 2 * max(units_by_count)
    threshold = (2 * target_fen - 1) * _UNITS_PER_TONNE
    high = (threshold + twice_largest - 1) // twice_largest
    low = 0
    while high - low > 1:
        candidate = (high + low) // 2
        if _paid_fen(units_by_count, candidate) >= target_fen:
            high = candidate
        else:
            low = candidate
    return high


def _prepare_bundle(bundle, index, goal_fen):
    path = f"bundles[{index}]"
    if not isinstance(bundle, dict):
        raise ValueError(f"{path} 须为字典")

    units = bundle.get("units")
    base_margin = bundle.get("base_margin_fen")
    extra = bundle.get("extra_fen")
    if not isinstance(units, list) or not units or any(type(unit) is not int or unit <= 0 for unit in units):
        raise ValueError(f"{path}.units 须为非空的正整数列表")
    if type(base_margin) is not int:
        raise ValueError(f"{path}.base_margin_fen 须为整数分")
    if type(extra) is not int or extra < 0:
        raise ValueError(f"{path}.extra_fen 须为非负整数分")

    required = extra + max(0, goal_fen - base_margin)
    units_by_count = Counter(units)
    return dict(
        units_by_count=units_by_count,
        base_margin_fen=base_margin,
        extra_fen=extra,
        required_transfer_fen=required,
        min_rate_fen=_minimum_rate(units_by_count, required),
    )


def _buyer_check(units_by_count, before_transfer_fen, rate_fen):
    paid = _paid_fen(units_by_count, rate_fen)
    balance = before_transfer_fen - paid
    return dict(rate_fen=rate_fen, transfer_fen=paid, balance_fen=balance, passes=balance >= 1)


def _seller_check(bundles, goal_fen, rate_fen):
    rows = []
    for index, bundle in enumerate(bundles):
        paid = _paid_fen(bundle["units_by_count"], rate_fen)
        gain = paid - bundle["extra_fen"]
        margin = bundle["base_margin_fen"] + gain
        rows.append(dict(
            bundle_index=index,
            min_rate_fen=bundle["min_rate_fen"],
            required_transfer_fen=bundle["required_transfer_fen"],
            transfer_fen=paid,
            incremental_gain_fen=gain,
            margin_fen=margin,
            goal_slack_fen=margin - goal_fen,
            passes=gain >= 0 and margin >= goal_fen,
        ))
    return dict(
        rate_fen=rate_fen,
        bundles=rows,
        min_incremental_gain_fen=min(row["incremental_gain_fen"] for row in rows),
        min_goal_slack_fen=min(row["goal_slack_fen"] for row in rows),
        passes=all(row["passes"] for row in rows),
    )


def evaluate(sales_fen, buyer_cost_fen, bundles, goal_fen=0):
    """按分/计费吨核算共同价格的闭区间与边界核验结果。

    每个已用班车提供逐票计费吨分子、原承运商毛利和承运商新增费用。
    每票金额四舍五入到整数分。买方须结余至少 1 分，且卖方每班
    须达到毛利目标、接本方货的增益非负。班车索引从 0 开始。
    """
    for name, value in (("sales_fen", sales_fen), ("buyer_cost_fen", buyer_cost_fen), ("goal_fen", goal_fen)):
        if type(value) is not int:
            raise ValueError(f"{name} 须为整数分")
    if not isinstance(bundles, list):
        raise ValueError("bundles 须为班车列表")

    before_transfer = sales_fen - buyer_cost_fen
    budget = before_transfer - 1
    checks = dict(buyer_at_max=None, buyer_above_max=None, buyer_at_zero=None,
                  seller_at_min=None, seller_below_min=None)
    result = dict(
        buyer_transfer_budget_fen=budget,
        buyer_max_rate_fen=None,
        buyer_budget_slack_fen=None,
        seller_goal_fen=goal_fen,
        seller_min_rate_fen=None,
        seller_tight_bundle_indices=[],
        has_intersection=False,
        intersection=None,
        reason=None,
        boundary_checks=checks,
    )
    if not bundles:
        result["reason"] = "NO_BUNDLES"
        return result

    prepared = [_prepare_bundle(bundle, index, goal_fen) for index, bundle in enumerate(bundles)]
    seller_min = max(bundle["min_rate_fen"] for bundle in prepared)
    result["seller_min_rate_fen"] = seller_min
    result["seller_tight_bundle_indices"] = [
        index for index, bundle in enumerate(prepared) if bundle["min_rate_fen"] == seller_min
    ]
    checks["seller_at_min"] = _seller_check(prepared, goal_fen, seller_min)
    if seller_min > 0:
        checks["seller_below_min"] = _seller_check(prepared, goal_fen, seller_min - 1)

    all_units = Counter()
    for bundle in prepared:
        all_units.update(bundle["units_by_count"])
    if budget < 0:
        result["reason"] = "INSUFFICIENT_BUYER_BUDGET"
        checks["buyer_at_zero"] = _buyer_check(all_units, before_transfer, 0)
        return result

    buyer_max = _minimum_rate(all_units, budget + 1) - 1
    checks["buyer_at_max"] = _buyer_check(all_units, before_transfer, buyer_max)
    checks["buyer_above_max"] = _buyer_check(all_units, before_transfer, buyer_max + 1)
    result["buyer_max_rate_fen"] = buyer_max
    result["buyer_budget_slack_fen"] = budget - checks["buyer_at_max"]["transfer_fen"]
    if seller_min <= buyer_max:
        result["has_intersection"] = True
        result["intersection"] = dict(min_rate_fen=seller_min, max_rate_fen=buyer_max)
    else:
        result["reason"] = "DISJOINT_PRICE_BOUNDS"
    return result
