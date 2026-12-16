"""逐票分摊外购服务成本及预算内临界费率。"""

from collections import Counter


GRAMS_PER_TONNE = 10**6
MM3_PER_M3 = 10**9
UNIT_DENOMINATORS = {
    "tonne": GRAMS_PER_TONNE,
    "m3": MM3_PER_M3,
    "billable": 16 * MM3_PER_M3,
}
POSITIONS = ("purchase", "carrier_requirement")
LEVELS = ("q25", "q50", "q75", "weighted_mean")


def _book_values(book):
    mm3, grams, tickets = book
    if any(type(value) is not int or value <= 0 for value in (mm3, grams, tickets)) or tickets != 1:
        raise ValueError("book 须为 [正整数 mm³, 正整数 g, 1]")
    return mm3, grams, tickets


def _rate_values(rate):
    numerator, denominator = rate
    if type(numerator) is not int or type(denominator) is not int or numerator < 0 or denominator <= 0:
        raise ValueError("费率须为非负整数分子和正整数分母")
    return numerator, denominator


def _unit_denominator(mechanism):
    if mechanism not in UNIT_DENOMINATORS:
        raise ValueError(f"未知计费口径 {mechanism!r}")
    return UNIT_DENOMINATORS[mechanism]


def _unit_numerator(book, mechanism):
    mm3, grams, _ = book
    if mechanism == "tonne":
        return grams
    if mechanism == "m3":
        return mm3
    # 登记吨与 5/16 倍登记方统一为分母 16 × 10⁹ 的计费吨。
    return max(grams * (UNIT_DENOMINATORS["billable"] // GRAMS_PER_TONNE), 5 * mm3)


def _rounded_fen(numerator, denominator):
    return (2 * numerator + denominator) // (2 * denominator)


def _total_fen(quantities, unit_denominator, rate):
    numerator, denominator = rate
    denominator *= unit_denominator
    return sum(count * _rounded_fen(units * numerator, denominator) for units, count in quantities)


def price(book, mechanism, rate):
    """按分/单位的有理数费率计价，单票金额按半分向上取整。"""
    unit_denominator = _unit_denominator(mechanism)
    units = _unit_numerator(_book_values(book), mechanism)
    numerator, denominator = _rate_values(rate)
    return _rounded_fen(units * numerator, unit_denominator * denominator)


def grid(books, rates):
    """按 rates.build()['rates'] 的全部可用费率逐票计费后汇总。"""
    counts = Counter(_book_values(book) for book in books)
    quantities = {
        mechanism: [(_unit_numerator(book, mechanism), count) for book, count in counts.items()]
        for mechanism in UNIT_DENOMINATORS
    }
    result = []
    for group, sample in rates.items():
        for position in POSITIONS:
            for mechanism, denominator in UNIT_DENOMINATORS.items():
                levels = sample.get(position, {}).get(mechanism, {})
                for level in LEVELS:
                    rate = levels.get(level)
                    if rate is None:
                        continue
                    numerator, rate_denominator = _rate_values(rate)
                    total = _total_fen(quantities[mechanism], denominator, (numerator, rate_denominator))
                    result.append(dict(group=group, position=position, mechanism=mechanism,
                                       level=level, rate=[numerator, rate_denominator], totalFen=total))
    return result


def break_even(books, mechanism, budgetFen):
    """找出逐票取整后仍在预算内的最高非负整数分/单位费率。"""
    denominator = _unit_denominator(mechanism)
    if type(budgetFen) is not int:
        raise ValueError("预算须为整数分")
    result = dict(mechanism=mechanism, budgetFen=budgetFen, reason=None,
                  maxRateFen=None, totalFen=None, nextTotalFen=None, slackFen=None)
    if budgetFen < 0:
        return dict(result, reason="NEGATIVE_BUDGET")

    counts = Counter(_book_values(book) for book in books)
    if not counts:
        return dict(result, reason="NO_TICKETS")

    quantities = [(_unit_numerator(book, mechanism), count) for book, count in counts.items()]
    largest = max(units for units, _ in quantities)
    # 仅最大一票的未取整金额达到预算 + 0.5 分时，总额已经超预算。
    threshold = (2 * budgetFen + 1) * denominator
    upper = (threshold + 2 * largest - 1) // (2 * largest)
    lower = 0
    while upper - lower > 1:
        candidate = (lower + upper) // 2
        if _total_fen(quantities, denominator, (candidate, 1)) <= budgetFen:
            lower = candidate
        else:
            upper = candidate

    total = _total_fen(quantities, denominator, (lower, 1))
    next_total = _total_fen(quantities, denominator, (upper, 1))
    return dict(result, maxRateFen=lower, totalFen=total, nextTotalFen=next_total, slackFen=budgetFen - total)
