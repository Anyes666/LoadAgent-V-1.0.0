"""Conditional settlement of one fixed vehicle. Money is integer fen.

The operator bears the vehicle charge. The guest pays the operator once.
Only the operator's freight margin has a target. Each active party must also
have positive contribution after its own additional costs. These costs must
exclude deductions already reflected in revenue and the vehicle charge.
No scenario amount establishes actual revenue, cost or a reported margin.
"""

MM3_PER_M3 = 10**9


def _amount(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def _accounts(a, b, ka, kb, c, owner, target):
    for party, revenue, extra in (("A", a, ka), ("B", b, kb)):
        _amount(extra, f"cost {party}")
        if revenue is None:
            if extra:
                raise ValueError("absent business cannot carry costs")
        else:
            _amount(revenue, f"revenue {party}")
    if c is not None:
        _amount(c, "vehicle charge")
    _amount(target, "margin target")
    if owner not in ("A", "B"):
        raise ValueError("owner must be A or B")
    operator, guest, ko, kg = (a, b, ka, kb) if owner == "A" else (b, a, kb, ka)
    if operator is None:
        raise ValueError("operator must have business")
    result = dict(owner=owner, shared=guest is not None, targetFen=target,
                  actualDirectPass=None, reportedVehiclePass=None)
    return result, operator, guest, ko, kg


def assess(a, b, ka, kb, c, owner, *, target=300000):
    """Return the inclusive payment interval and vehicle charge ceiling.

    None for a or b means no business, while zero is active zero revenue.
    A missing c leaves feasibility unknown unless even a free truck fails.
    maxCFen is None if no nonnegative vehicle charge can work. Payment
    endpoints are populated only for a feasible specified c.
    """
    result, operator, guest, ko, kg = _accounts(a, b, ka, kb, c, owner, target)
    # Strictly positive in integer fen requires at least one fen.
    required = max(target, ko + 1)
    upper = 0 if guest is None else guest - kg - 1
    ceiling = operator + upper - required
    if upper < 0 or ceiling < 0:
        return dict(result, feasible=False, maxCFen=None, pMinFen=None, pMaxFen=None)
    if c is None or c > ceiling:
        return dict(result, feasible=None if c is None else False, maxCFen=ceiling,
                    pMinFen=None, pMaxFen=None)
    lower = max(0, c + required - operator)
    return dict(result, feasible=True, maxCFen=ceiling, pMinFen=lower, pMaxFen=upper)


def book(a, b, ka, kb, c, owner, p, *, target=300000):
    """Post a supplied hypothetical payment, including failed scenarios.

    For sole operation only None or zero is allowed as payment. With unknown
    c the guest contribution can still be computed. Unobserved margins and
    comparisons remain None, except that a failed guest already rules out
    success for both parties.
    """
    result, operator, guest, ko, kg = _accounts(a, b, ka, kb, c, owner, target)
    if guest is None and p is None:
        p = 0
    _amount(p, "payment")
    if guest is None and p:
        raise ValueError("sole operation has no internal payment")
    transfer_a, transfer_b = (p, -p) if owner == "A" else (-p, p)
    margin = None if c is None else operator + p - c
    op_net = None if margin is None else margin - ko
    guest_net = None if guest is None else guest - kg - p
    net_a, net_b = (op_net, guest_net) if owner == "A" else (guest_net, op_net)
    combined = None if c is None else operator + (0 if guest is None else guest) - c - ko - kg
    margin_pass = None if margin is None else margin >= target
    positive = None if op_net is None else op_net > 0
    if guest_net is not None and guest_net <= 0:
        positive = False
    return dict(result, pFen=p, transferAFen=transfer_a, transferBFen=transfer_b,
                internalBalanceFen=transfer_a + transfer_b,
                contributionAFen=net_a, contributionBFen=net_b,
                operatingMarginFen=margin, combinedContributionFen=combined,
                marginPass=margin_pass, positivePass=positive, passes=positive and margin_pass)


def volume_payment(mm3, rate_fen_m3):
    """Round up once on the total guest volume of one vehicle."""
    _amount(mm3, "guest volume", 1)
    _amount(rate_fen_m3, "volume rate")
    return (mm3 * rate_fen_m3 + MM3_PER_M3 - 1) // MM3_PER_M3


def uniform_rate_interval(rows):
    """Intersect integer fen/m³ ranges, without choosing a rate.

    Each row is (total guest mm³, minimum payment, maximum payment).
    Use zero for no minimum and None for no maximum. Only include guest
    transactions with known bounds. An empty input adds no constraints.
    An inverted interval or incompatible rounding gives no solution.
    """
    low, high = 0, None
    for volume, lower, upper in rows:
        _amount(volume, "guest volume", 1)
        _amount(lower, "payment minimum")
        # ceil(r * volume / 10^9) >= lower iff r * volume > (lower-1)*10^9.
        if lower:
            low = max(low, (lower - 1) * MM3_PER_M3 // volume + 1)
        if upper is not None:
            _amount(upper, "payment maximum")
            cap = upper * MM3_PER_M3 // volume
            high = cap if high is None else min(high, cap)
    if high is not None and low > high:
        return dict(feasible=False, minRateFenM3=None, maxRateFenM3=None)
    return dict(feasible=True, minRateFenM3=low, maxRateFenM3=high)
