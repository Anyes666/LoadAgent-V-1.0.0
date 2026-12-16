"""固定委托班次的撤货节省额。全班撤销时假设原实付款可全退。

金额均为整数分。bus = (全班购位费 P, 全班增量成本 E, 原票数 N)。
每票 h = 2 * 原委托作业秒，E = 12090 + Σh。原班还留有任何一票，
就继续承担 120 元等待和 90 人秒查验。调用方按原班归集并核实票号唯一。
"""

_FIXED = 12_090


def _validate(bus, count, prices, labor):
    purchase, extra, size = bus
    if (type(purchase) is not int or type(extra) is not int or type(size) is not int
            or size <= 0 or count > size or prices > purchase or labor + _FIXED > extra):
        raise ValueError("原班票数、购位费或增量成本不符")
    if count == size and (prices != purchase or labor + _FIXED != extra):
        raise ValueError("整班撤货与原班合计不符")


def exact(bus, dropped):
    """撤下 dropped = [(p, h), ...] 后实际少付的金额，保留其他票原班次。"""
    prices = labor = 0
    for p, h in dropped:
        if type(p) is not int or type(h) is not int or p < 0 or h < 0:
            raise ValueError("购位费和人工费须为非负整数分")
        prices += p
        labor += h
    _validate(bus, len(dropped), prices, labor)
    purchase, extra, size = bus
    before = max(purchase, extra)
    if len(dropped) == size:
        return before
    return before - max(purchase - prices, extra - labor)


def upper(bus, terms):
    """对 terms = [(p, h, a), ...] 的任意子集 S，上界覆盖 D(S) + Σ_S a。

    a 是每票有符号调整额。设 C=max(P,E)，T=C-P，J=C-E。
    未撤空时 D(S)=min(T+Σ_S p, J+Σ_S h)。任意两支的凸组合仍是上界，
    加上调整后逐票取正部即可同时覆盖所有子集。整班可撤时另核全退。
    固定五个权重，一次遍历，额外空间为常数。
    """
    # 候选仅一票时可直接核对撤与不撤，避免计算五组松弛值。
    if len(terms) == 1:
        p, h, a = terms[0]
        if type(a) is not int:
            raise ValueError("调整额须为整数分")
        return max(0, exact(bus, [(p, h)]) + a)
    prices = labor = adjustment = 0
    by_price = by_labor = quarter = half = three_quarters = 0
    for p, h, a in terms:
        if type(p) is not int or type(h) is not int or type(a) is not int or p < 0 or h < 0:
            raise ValueError("购位费和人工费须为非负整数分，调整额须为整数分")
        prices += p
        labor += h
        adjustment += a
        x, y = p + a, h + a
        by_price += max(0, x)
        by_labor += max(0, y)
        quarter += max(0, x + 3*y)
        half += max(0, x + y)
        three_quarters += max(0, 3*x + y)
    _validate(bus, len(terms), prices, labor)
    purchase, extra, size = bus
    before = max(purchase, extra)
    t, j = before - purchase, before - extra
    # 被界定的值为整数分，凸组合在全班求和后才可向下取整。
    bound = min(t + by_price, j + by_labor, (t + 3*j + quarter) // 4,
                (t + j + half) // 2, (3*t + j + three_quarters) // 4)
    if len(terms) == size:
        return max(bound, before + adjustment)
    return bound
