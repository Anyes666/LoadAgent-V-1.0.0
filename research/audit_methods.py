"""Selected pure audit functions. No source paths, file readers or private tables."""
from decimal import Decimal, InvalidOperation
from datetime import datetime
import datetime as dt
from collections import Counter, defaultdict

CENT = Decimal("0.01")

def clean(v):
    if v is None:return ''
    if isinstance(v,(dt.datetime,dt.date)):return v.isoformat(sep=' ') if isinstance(v,dt.datetime) else v.isoformat()
    return str(v).strip()


def nonempty(rows, fields):
    return {r.fields[k] for r in rows for k in fields if r.fields.get(k, '')}


def number(value):
    try:
        result = Decimal(value)
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def clock(value):
    if len(value) < 16:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def canonical(rows, fields, parser=number):
    original = nonempty(rows, fields)
    parsed = {parser(v) for v in original}
    if not original:
        return None, 'missing'
    if None in parsed:
        return None, 'unparseable'
    if len(parsed) > 1:
        return None, 'multiple_values'
    return parsed.pop(), 'unique'


def duration_profile(values):
    rows = sorted(values)
    clean = [n for n in rows if n >= 0]
    out = dict(present=len(rows), negative=len(rows)-len(clean), zero=sum(n == 0 for n in rows), nonnegative=len(clean))
    if rows:
        out['min_seconds'] = rows[0]
    if clean:
        for p in (50, 90, 95):
            out[f'p{p}_seconds'] = clean[(p*len(clean)+99)//100 - 1]
        out.update(max_seconds=clean[-1], at_most_24h=sum(n <= 86400 for n in clean),
                   at_most_48h=sum(n <= 172800 for n in clean))
    return out


def decimal(value):
    if value in ('', None):
        return None
    try:
        out = Decimal(str(value))
    except InvalidOperation:
        return None
    return out if out.is_finite() else None


def qtl(values, p):
    position = Decimal(len(values)-1)*Decimal(str(p))
    lo = int(position)
    hi = min(len(values)-1, lo+1)
    return values[lo] + (values[hi]-values[lo])*(position-lo)


def profile(values, cohort):
    nums = sorted(v for v in values if v is not None)
    out = dict(n=len(nums), cohort=cohort, missing=cohort-len(nums))
    if not nums:
        return out
    return out | dict(negative=sum(v < 0 for v in nums), zero=sum(v == 0 for v in nums),
                      sum=sum(nums), min=nums[0], p25=qtl(nums, .25), median=qtl(nums, .5), p75=qtl(nums, .75),
                      p90=qtl(nums, .9), max=nums[-1])


def require(condition, message):
    if not condition:
        raise ValueError(message)


def money(value, ref):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f'{ref} 不是可辨金额') from error
    require(number.is_finite(), f'{ref} 金额非有限数')
    return number


def known_sum(values):
    present = [value for value in values if value is not None]
    return len(present), sum(present, Decimal(0)) if present else None


def delta(a, b):
    return None if a is None or b is None else a - b


def result(residual):
    if residual is None:
        return 'NOT_COMPARABLE'
    return 'MATCH' if abs(residual) <= CENT else 'MISMATCH'


def relation(node, **references):
    if not node:
        return "EMPTY"
    return "|".join(k for k, v in references.items() if v and node == v) or "OTHER"


def common_support(paired, name, keys):
    complete = paired.loc[paired[keys].ne("").all(axis=1)]
    counts = complete.groupby([*keys, "direct"], sort=False).negative.agg(["size", "sum"]).unstack("direct")
    support = counts.dropna().astype(int)
    support = support.assign(_pooled=support[("size", True)] + support[("size", False)]).sort_values(
        "_pooled", ascending=False, kind="stable"
    )
    a, b = (support[("size", group)] for group in (True, False))
    x, y = (support[("sum", group)] for group in (True, False))
    require(len(support) > 0 and a.sum() > 0 and b.sum() > 0, name + " no common support")
    wa, wb = a / a.sum(), b / b.sum()
    pa, pb = x / a, y / b
    symmetric_within = ((wa + wb) * (pa - pb) / 2).sum()
    symmetric_mix = ((wa - wb) * (pa + pb) / 2).sum()
    direct_all = float(paired.loc[paired.direct, "negative"].mean())
    unlinked_all = float(paired.loc[~paired.direct, "negative"].mean())
    outside = ((direct_all - x.sum() / a.sum()) - (unlinked_all - y.sum() / b.sum()))
    require(abs(direct_all - unlinked_all - symmetric_within - symmetric_mix - outside) < 1e-10,
            name + " decomposition did not close")
    summary = dict(definition=name, joint_strata=len(support), complete_strata=len(counts),
                   direct_complete=int(complete.direct.sum()), unlinked_complete=int((~complete.direct).sum()),
                   direct_n=int(a.sum()), unlinked_n=int(b.sum()), direct_negative=int(x.sum()),
                   unlinked_negative=int(y.sum()), direct_common_rate=float(x.sum() / a.sum()),
                   unlinked_common_rate=float(y.sum() / b.sum()),
                   common_rate_difference=float(x.sum() / a.sum() - y.sum() / b.sum()),
                   full_rate_difference=direct_all - unlinked_all, within=float(symmetric_within),
                   composition=float(symmetric_mix), coverage_term=float(outside),
                   strata_direct_rate_higher=int((pa > pb).sum()),
                   strata_direct_rate_equal=int((pa == pb).sum()),
                   strata_direct_rate_lower=int((pa < pb).sum()))
    rows = [
        dict(definition=name, stratum_rank=i, opened_date=(key[-1] if "day" in keys else ""),
             direct_n=int(a.loc[key]), unlinked_n=int(b.loc[key]), direct_negative=int(x.loc[key]),
             unlinked_negative=int(y.loc[key]), rate_diff=float(pa.loc[key] - pb.loc[key]))
        for i, key in enumerate(support.index, 1)
    ]
    return summary, rows


def summarize_gap(rows, orders, raw_members):
    counts = Counter()
    date_summary = defaultdict(Counter)
    for row in rows:
        linked = int(row['linked_tickets'])
        vehicle = int(float(row['head_tickets']))
        gap = vehicle - linked
        counts['main_batches'] += 1
        counts['linked_tickets'] += linked
        counts['head_tickets'] += vehicle
        counts['gap_tickets'] += gap
        counts['head_gt_linked_batches'] += gap > 0
        counts['head_eq_linked_batches'] += gap == 0
        counts['head_lt_linked_batches'] += gap < 0
        counts['all_four_batches'] += row['all_four'] == 'True'
        counts['strict_batches'] += row['route_and_clocks'] == 'True'
        counts['strict_tickets'] += linked if row['route_and_clocks'] == 'True' else 0
        group = date_summary[row['departure_day']]
        group.update(dict(batches=1, linked=linked, head=vehicle, gap=gap, gap_batches=int(gap > 0)))
    counts['min_gap_tickets'] = min(int(float(row['head_tickets'])) - int(row['linked_tickets']) for row in rows)
    counts['max_gap_tickets'] = max(int(float(row['head_tickets'])) - int(row['linked_tickets']) for row in rows)
    counts['order_rows_with_both_batch_roles'] = sum(bool(batch and start) for _, batch, start, _ in orders.values())
    counts['order_rows_with_origin_batch'] = sum(bool(start) for _, _, start, _ in orders.values())
    counts['known_manifest_main_batch_intersection'] = len({m for _, _, _, m in orders.values() if m} & raw_members.keys())
    counts['known_manifest_order_intersection'] = len({o for o, _, _, m in orders.values() if m} &
                                                     {o for tickets in raw_members.values() for o in tickets})
    return counts, [dict(departure_day=day, **group) for day, group in sorted(date_summary.items())]
