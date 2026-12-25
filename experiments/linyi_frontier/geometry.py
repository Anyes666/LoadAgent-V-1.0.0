"""Necessary vehicle counts for the public, aligned two-layer loading model.

Pool identical kinds across every ticket and vehicle. If a type can stack s
high, n boxes require at least ceil(n/s) disjoint floor rectangles even in
this relaxation. Mass and volume give independent bounds.

For an axis of length C the following integer maps send any collection of
positive lengths summing to at most C to weights summing to at most D.

* Identity: D=C. Threshold t: use 0 below t, C above C-t, identity elsewhere.
  If a length exceeds C-t, the remaining lengths sum to less than t. Such
  a length is unique since t <= ceil(C/2) and lengths are integral.
* Round k: D=k*C. Put z=(k+1)*x/C. Charge k*x if z is integral, otherwise
  C*floor(z). If every z is integral the claim follows by summing k*x.
  Otherwise sum floor(z) <= k, and k*x <= C*z at every integral z.

Why products work: on each axis retain all pairwise precedences of disjoint
projections of the original rectangles. They form a DAG. Each directed path
uses at most C original length and hence at most D transformed length. Place
each transformed interval after its longest predecessor path. This preserves
every required separation, so the new rectangles fit in Dx by Dy and their
total transformed area is at most Dx*Dy. Zero weights are harmless. Taking
the smaller product over physically possible rotations independently for
each column only lowers demand. Sum over vehicles and round up once.
Passing these tests supplies no packing witness. No solver status is used.
"""
from functools import lru_cache
from itertools import product
from math import gcd
from typing import NamedTuple


class _Axis(NamedTuple):
    family: str
    parameter: int
    capacity: int
    weights: dict


def _axes(size, sides):
    """Fixed menu per case, with at most eight distinct threshold breakpoints."""
    yield _Axis("identity", 0, size, {x: x for x in sides})
    # A threshold cannot improve identity unless at least one side grows.
    # Between consecutive growth events increasing t can only zero more sides.
    cuts = sorted({size-x+1 for x in sides if 2*x > size and x < size})
    if len(cuts) > 8:
        cuts = [cuts[j*(len(cuts)-1)//7] for j in range(8)]
    for t in cuts:
        yield _Axis("threshold", t, size,
                    {x: 0 if x < t else size if x > size-t else x for x in sides})
    for k in range(1, 13):
        weights = {}
        for x in sides:
            q, r = divmod((k+1)*x, size)
            weights[x] = size*q if r else k*x
        yield _Axis("round", k, size*k, weights)


def _ceil(n, d):
    return (n+d-1)//d


class Geometry:
    """One instance per parsed Case. Groups contain distinct customer IDs."""

    def __init__(self, case):
        self.vehicle = tuple(case.vehicle)
        length, width, height, _ = self.vehicle
        self.kinds = dict(case.kinds)
        self.orders = {i: tuple(row.items()) for i, row in case.customers.items()}
        self.options, self.layers = {}, {}
        for k, (a, b, h, mass, _, bearing) in self.kinds.items():
            self.options[k] = tuple((x, y) for x, y in sorted({(a, b), (b, a)})
                                    if x <= length and y <= width and h <= height)
            self.layers[k] = 2 if 2*h <= height and a*b*bearing >= 100000*mass else 1

        # Precompute every nontrivial product on all admissible kinds.
        keys = sorted(k for k, opts in self.options.items() if opts)
        x_axes = _axes(length, {x for k in keys for x, _ in self.options[k]})
        y_axes = _axes(width, {y for k in keys for _, y in self.options[k]})
        area = [self.kinds[k][0]*self.kinds[k][1] for k in keys]
        self.pairs = []
        rows, seen = [], set()
        for u, v in product(x_axes, y_axes):
            cap = u.capacity*v.capacity
            row = [min(u.weights[x]*v.weights[y] for x, y in self.options[k]) for k in keys]
            if all(w*length*width <= a*cap for w, a in zip(row, area)):
                continue
            factor = gcd(cap, *row)
            signature = tuple(w//factor for w in [cap, *row])
            if signature not in seen:
                seen.add(signature)
                self.pairs.append((u, v))
                rows.append([cap, *row])

        # One unsigned field per inequality, with one extra high guard bit.
        # Both demand and b*capacity fit below the guard: each coefficient is
        # <= capacity and we only test b below the total number of columns.
        total = sum(n for row in self.orders.values() for _, n in row)
        self.bits = 1 + (total*max((row[0] for row in rows), default=1)).bit_length()
        shifts = range(0, self.bits*len(rows), self.bits)
        self.guards = sum(1 << (j+self.bits-1) for j in shifts)
        self.capacity = sum(row[0] << j for row, j in zip(rows, shifts))
        self.weights = {k: sum(row[i] << j for row, j in zip(rows, shifts))
                        for i, k in enumerate(keys, 1)}
        self._cached = lru_cache(maxsize=4096)(self._evaluate)

    def _counts(self, group):
        if len(set(group)) != len(group):
            raise ValueError("duplicate customer in geometry group")
        totals = {}
        for i in group:
            for k, n in self.orders[i]:
                totals[k] = totals.get(k, 0) + n
        return tuple(sorted(totals.items()))

    def _evaluate(self, counts):
        """Return bound, method, numerator, denominator and product index."""
        if not counts:
            return 0, "EMPTY", 0, 1, None
        length, width, height, payload = self.vehicle
        mass = volume = floor = demand = columns = 0
        for k, n in counts:
            if not self.options[k]:
                return 10**9, "DIMENSION", n, 0, k
            a, b, h, m, _, _ = self.kinds[k]
            q = _ceil(n, self.layers[k])
            mass += n*m
            volume += n*a*b*h
            floor += q*a*b
            columns += q
            demand += q*self.weights[k]
        basic = [("MASS", mass, payload), ("VOLUME", volume, length*width*height),
                 ("FLOOR", floor, length*width)]
        low, method, num, den = max((_ceil(n, d), name, n, d) for name, n, d in basic)

        def violations(b):
            # Guards prevent borrow between fields. A guard clears iff the
            # corresponding b*capacity is strictly below demand.
            return self.guards & ~(self.guards + b*self.capacity - demand)

        if low >= columns or not violations(low):
            return low, method, num, den, None
        high = columns
        while low+1 < high:
            mid = (low+high)//2
            if violations(mid):
                low = mid
            else:
                high = mid
        bad = violations(low)
        i = ((bad & -bad).bit_length()-1)//self.bits
        num = (demand >> (i*self.bits)) & ((1 << self.bits)-1)
        u, v = self.pairs[i]
        return high, "DFF", num, u.capacity*v.capacity, i

    def lower(self, group: tuple[int, ...]) -> int:
        return self._cached(self._counts(group))[0]

    def reason(self, group: tuple[int, ...]) -> dict:
        """Return one maximizing inequality. Zero capacity means no orientation."""
        counts = self._counts(group)
        low, method, num, den, index = self._cached(counts)
        proof = dict(method=method, lower=low, numerator=num, denominator=den,
                     vehicle=list(self.vehicle), group=list(group), terms=[])
        if method == "DIMENSION":
            proof["impossible_kind"] = index
        if method == "DFF":
            u, v = self.pairs[index]
            proof["axes"] = [dict(family=p.family, parameter=p.parameter, capacity=p.capacity)
                             for p in (u, v)]
        for k, n in counts:
            if method == "DIMENSION" and k != index:
                continue
            spec = self.kinds[k]
            a, b, h, mass, _, _ = spec
            q = _ceil(n, self.layers[k])
            term = dict(kind=k, spec=list(spec), count=n, layers=self.layers[k], columns=q)
            if method == "DFF":
                term["rotations"] = [[x, y, u.weights[x], v.weights[y]] for x, y in self.options[k]]
                term["demand"] = q*min(f*g for _, _, f, g in term["rotations"])
            else:
                term["demand"] = {"MASS": n*mass, "VOLUME": n*a*b*h,
                                  "FLOOR": q*a*b, "DIMENSION": n}[method]
            proof["terms"].append(term)
        return proof
