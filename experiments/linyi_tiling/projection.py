"""Necessary conditions for packing freely rotatable rectangles on a unit grid.

The caller supplies floor rectangles, one per required column. This module
does not decide what can be stacked. No relaxation supplies a placement.
"""
from collections import Counter, defaultdict
from collections.abc import Mapping
from math import isfinite


VERSION = "projection-v1"
_MAX_SIDE = 96
_MAX_PIECES = 64
_MAX_TYPES = 16
_MAX_SLACK = 64
_MAX_PERIOD = 17


def _inventory(shapes):
    counts = Counter()
    if isinstance(shapes, Mapping):
        shapes = ((a, b, n) for (a, b), n in shapes.items())
    for a, b, *rest in shapes:
        n, = rest or (1,)
        if any(type(v) is not int for v in (a, b, n)):
            raise TypeError("integer sides and multiplicities required")
        if min(a, b) <= 0 or n < 0:
            raise ValueError("positive sides and nonnegative multiplicities required")
        if n:
            counts[min(a, b), max(a, b)] += n
    return sorted(counts.items())


def _line_gap(groups, size, axis):
    """A line crosses each piece at most once. Bit k means sum k is possible."""
    bits, mask = 1, (1 << (size + 1)) - 1
    for turns, n in groups:
        for _ in range(n):
            old = bits
            for turn in turns:
                bits |= old << turn[axis]
            bits &= mask
    return size + 1 - bits.bit_length()


def _weights(side, extent, period):
    """Possible interval sums of p*[i % p == 0] - 1, or constant 1 for p=1.

    Position zero maximizes the sum. When the interval fits at offset one,
    that offset realizes the minimum. There are at most two values.
    """
    if period == 1:
        return (side,)
    r = side % period
    if r == 0:
        return (0,)
    if side == extent:
        return (period - r,)
    return (-r, period - r)


def _color_proof(groups, length, width, slack):
    """Exact integer subset sum for a family of periodic product colorings.

    Every empty cell is treated as a 1x1 piece. For a certificate, start at
    {0} and add one value from each 'values' list 'count' times. The board
    weight 'target' is absent from the resulting set even ignoring overlap.
    """
    items = groups + ([(((1, 1),), slack)] if slack else [])
    for p in range(1, min(_MAX_PERIOD, length) + 1):
        for q in range(1, min(_MAX_PERIOD, width) + 1):
            if p == q == 1:
                continue
            target = _weights(length, length, p)[0] * _weights(width, width, q)[0]
            bits, offset, terms = 1, 0, []
            for turns, n in items:
                values = sorted({u * v for a, b in turns
                                 for u in _weights(a, length, p)
                                 for v in _weights(b, width, q)})
                terms.append(dict(count=n, values=values))
                offset += values[0] * n
                shifts = [v - values[0] for v in values[1:]]
                if shifts:
                    for _ in range(n):
                        old = bits
                        for shift in shifts:
                            bits |= old << shift
            if target < offset or not ((bits >> (target - offset)) & 1):
                return dict(periods=[p, q], target=target, terms=terms)
    return None


def _project(model, groups, size, cross, slack, transpose):
    """Project starts onto one axis. Track the two parities of the other axis.

    In each unit slice a block of thickness b consumes floor(b/2) cells
    of each color plus one of its starting color for odd b. The occupancy
    changes only at its two ends. An even side's start parity can be dropped
    in both projections as its color contribution is independent of it.
    """
    changes = [[[] for _ in range(size)] for _ in range(2)]
    starts, ends = [[] for _ in range(size)], [[] for _ in range(size)]
    counts = defaultdict(list)
    for group, (turns, n) in enumerate(groups):
        for orientation, (dx, dy) in enumerate(turns):
            a, b = (dy, dx) if transpose else (dx, dy)
            for i in range(size - a + 1):
                for c in range(2 if b % 2 and b < cross else 1):
                    x, y = (c, i) if transpose else (i, c)
                    var = model.NewIntVar(0, min(n, cross // b), "")
                    key = (group, orientation, x % 2 if dx % 2 else 0,
                           y % 2 if dy % 2 else 0)
                    counts[key].append(var)
                    starts[i].append(var)
                    if i + a < size:
                        ends[i + a].append(b * var)
                    for color in range(2):
                        use = b // 2 + int(b % 2 and color == c)
                        if use:
                            changes[color][i].append(-use * var)
                            if i + a < size:
                                changes[color][i + a].append(use * var)

    # Among feasible placements take one minimizing the sum of x+y starts.
    # Every non-boundary start must touch a preceding end along at least one
    # unit of its side, or that rectangle could move back one grid step.
    # Different simultaneous starts require disjoint units of such contact.
    for i in range(1, size):
        model.Add(sum(starts[i]) <= sum(ends[i]))
    gaps = []
    for color in range(2):
        capacity = (cross + 1 - color) // 2
        previous = capacity
        for delta in changes[color]:
            gap = model.NewIntVar(0, min(slack, capacity), "")
            model.Add(gap == previous + sum(delta))
            gaps.append(gap)
            previous = gap
    model.Add(sum(gaps) == slack)
    return counts


def _solve(groups, length, width, slack, limit, seed):
    import ortools
    from ortools.sat.python import cp_model

    model = cp_model.CpModel()
    left = _project(model, groups, length, width, slack, False)
    top = _project(model, groups, width, length, slack, True)
    totals = defaultdict(list)
    for key in sorted(left.keys() | top.keys()):
        model.Add(sum(left[key]) == sum(top[key]))
        totals[key[0]].extend(left[key])
    for i, (_, n) in enumerate(groups):
        model.Add(sum(totals[i]) == n)

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = seed
    solver.parameters.max_deterministic_time = limit
    status = solver.Solve(model)
    return dict(ortools=ortools.__version__, solver_status=solver.StatusName(status),
                branches=solver.NumBranches(), conflicts=solver.NumConflicts())


def check(shapes, length=60, width=25, limit=2.0, seed=0):
    """Return INFEASIBLE on contradiction, UNKNOWN otherwise.

    Accept (a,b) or (a,b,count) entries, or a mapping {(a,b): count}.
    Limit is deterministic CP-SAT time, not elapsed seconds. Zero runs only
    the integer filters. Reproduce solver checks with the same OR-Tools build.
    A CP-SAT refutation relies on the solver, without a separate proof log.
    """
    if any(type(v) is not int for v in (length, width, seed)):
        raise TypeError("integer dimensions and seed required")
    if min(length, width) <= 0 or not 0 <= seed < 2**31:
        raise ValueError("positive dimensions and seed in [0, 2**31) required")
    if type(limit) not in (float, int) or not isfinite(limit) or limit < 0:
        raise ValueError("finite nonnegative limit required")
    inventory = _inventory(shapes)
    slack = length * width - sum(a * b * n for (a, b), n in inventory)
    info = dict(version=VERSION, length=length, width=width, slack=slack,
                inventory=[[a, b, n] for (a, b), n in inventory], limit=limit, seed=seed)

    def finish(reason, impossible=False, **extra):
        return dict(info, status="INFEASIBLE" if impossible else "UNKNOWN",
                    reason=reason, **extra)

    if slack < 0:
        return finish("area", True)
    groups = []
    for (a, b), n in inventory:
        turns = tuple((x, y) for x, y in sorted({(a, b), (b, a)})
                      if x <= length and y <= width)
        if not turns:
            return finish("no_orientation", True, shape=[a, b])
        groups.append((turns, n))
    if not inventory:
        return finish("empty")
    if (max(length, width) > _MAX_SIDE or len(groups) > _MAX_TYPES
            or sum(n for _, n in groups) > _MAX_PIECES or slack > _MAX_SLACK):
        return finish("size_limit")

    for axis, (size, lines) in enumerate(((length, width), (width, length))):
        gap = _line_gap(groups, size, axis)
        if gap * lines > slack:
            return finish("line_gap", True, size=size, lines=lines, minimum_gap=gap)
    proof = _color_proof(groups, length, width, slack)
    if proof:
        return finish("color_sum", True, proof=proof)
    if not limit:
        return finish("solver_disabled")
    try:
        result = _solve(groups, length, width, slack, limit, seed)
    except ImportError:
        return finish("solver_unavailable")
    status = result["solver_status"]
    if status == "INFEASIBLE":
        return finish("projection", True, **result)
    if status in ("FEASIBLE", "OPTIMAL"):
        return finish("relaxation_feasible", **result)
    return finish("solver_" + status.lower(), **result)
