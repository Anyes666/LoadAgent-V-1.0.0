"""Exact minor-unit allocation and explicit reconciliation for a declared cost pool."""
from fractions import Fraction


def allocate_cents(amount, weights):
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
        raise ValueError('cost_pool_requires_nonnegative_integer_cents')
    if not weights:
        return {'allocations': {}, 'unallocated_cents': amount}
    values = {}
    for key, value in weights.items():
        if isinstance(value, bool):
            raise ValueError('allocation_weight_invalid')
        weight = Fraction(str(value))
        if weight <= 0:
            raise ValueError('allocation_weight_invalid')
        values[str(key)] = weight
    denominator = sum(values.values())
    exact = {k: amount * v / denominator for k, v in values.items()}
    assigned = {k: int(v) for k, v in exact.items()}
    ordered = sorted(values, key=lambda k: (-(exact[k] - assigned[k]), k))
    for key in ordered[:amount - sum(assigned.values())]:
        assigned[key] += 1
    return {'allocations': assigned, 'unallocated_cents': 0}


def reconcile_costs(pool_cents, allocations, unallocated_cents):
    amounts = [pool_cents, unallocated_cents, *allocations.values()]
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in amounts):
        raise ValueError('reconciliation_requires_nonnegative_integer_cents')
    difference = sum(allocations.values()) + unallocated_cents - pool_cents
    return {'status': 'BALANCED' if difference == 0 else 'MISMATCH',
            'difference_cents': difference, 'pool_cents': pool_cents}
