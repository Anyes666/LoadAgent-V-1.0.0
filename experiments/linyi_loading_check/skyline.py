"""Bounded search for floor witnesses. Failure never certifies a rejection."""
from collections import Counter
from functools import lru_cache
from random import Random

from .blocks import tile


def _starts(rng):
    def fixed(level, budget):
        for swap in (False, True):
            for rule in ("fill", "long", "wide", "edge"):
                yield level, swap, rule, budget

    yield from fixed("SKYLINE", 256)
    yield from fixed("SKYLINE", 4096)
    # Vary early decisions at a fixed seed. These weights only change branch
    # order. They never delete cargo or enter any geometric constraint.
    for i in range(128):
        weights = [rng.random() ** 1.5 for _ in range(4)]

        def order(size, a, b, flush, contact, coeff=weights):
            p, q, r, s = coeff
            return (p*size/100 + q*flush + r*(contact+b)/25 + s*rng.random(),)

        yield "RESTART", bool(i % 2), order, 640
    yield from fixed("DEEP", 32768)


def witness(shapes, length, width, limit, seed=0):
    """A per-list total state cap. Fall back to the full model when no plan is found."""
    counts = Counter(tuple(sorted(p)) for p in shapes)
    slack = length*width-sum(a*b for a, b in shapes)
    if not limit or max(length, width) > 128 or len(shapes) > 96 or slack > 700:
        return None, {}
    if len(shapes) <= 10:
        # Small negative instances are cheaper to settle in the complete model.
        limit = min(limit, 8192)
    used = {}
    if slack == 0:
        rectangles, used["BLOCKS"] = tile(shapes, length, width, min(65536, limit))
        if rectangles:
            return rectangles, used
    left = limit - sum(used.values())
    kinds = tuple(sorted(counts, key=lambda q: (-q[0]*q[1], -q[1], -q[0])))
    initial = tuple(counts[q] for q in kinds)
    for name, swap, rule, budget in _starts(Random(seed)):
        if left <= 0:
            break
        span, rows = (width, length) if swap else (length, width)
        found, visited = _start(span, rows, kinds, initial, slack, rule, min(budget, left))
        left -= visited
        used[name] = used.get(name, 0)+visited
        if found:
            buckets = {q: [] for q in kinds}
            for x, y, a, b in found:
                buckets[tuple(sorted((a, b)))].append((y, x, b, a) if swap else (x, y, a, b))
            return [buckets[tuple(sorted(shape))].pop() for shape in shapes], used
    return None, used


def _start(span, rows, kinds, initial, slack, rule, budget):
    # Order by geometry alone. Treat interchangeable rectangles as a count.
    variants = [(i, a, b, a*b) for i, (s, l) in enumerate(kinds)
                for a, b in ([(s, l)] if s == l else [(l, s), (s, l)]) if a <= span and b <= rows]
    dead, path = set(), []
    visited = 0

    @lru_cache(maxsize=4096)
    def cuts(counts):
        # On a line, every remaining column contributes either side length
        # or nothing. A subset-sum deficit is unavoidable empty space.
        bits = 1
        for (a, b), n in zip(kinds, counts):
            for _ in range(n):
                bits |= (bits << a) | (bits << b)
        return tuple(d - ((bits & ((1 << (d+1))-1)).bit_length()-1)
                     for d in range(max(span, rows)+1))

    def visit(edge, counts, remaining, waste):
        nonlocal visited
        if remaining == 0:
            return True
        if visited >= budget:
            return False
        key = (min(edge, edge[::-1]), counts)
        if key in dead:
            return False
        visited += 1
        dead.add(key)
        x = min(edge)
        if x >= span:
            return False
        if waste <= rows or remaining <= 6:
            gap = cuts(counts)
            if sum(gap[span-u] for u in edge) > waste:
                return False
            # Between successive changes in the contour, every free run
            # has constant width. Sum line deficits in this direction only.
            debt = 0
            levels = sorted(set(edge))
            for start, stop in zip(levels, levels[1:] + [span]):
                if start == span:
                    break
                run = 0
                for u in edge:
                    if u <= start:
                        run += 1
                    elif run:
                        debt += (stop-start)*gap[run]
                        run = 0
                debt += (stop-start)*gap[run]
                if debt > waste:
                    return False
        y = edge.index(x)
        end = y + 1
        while end < rows and edge[end] == x:
            end += 1
        before = edge[y-1] if y else span
        after = edge[end] if end < rows else span
        width = end-y
        options = []
        for i, a, b, size in variants:
            if not counts[i] or b > width or x+a > span:
                continue
            flush = int(b == width) + int(x+a == span)
            contact = min(a, before-x) + (min(a, after-x) if b == width else 0)
            if callable(rule):
                score = rule(size, a, b, flush, contact)
            elif rule == "long":
                score = (size, a, flush)
            elif rule == "wide":
                score = (size, b, flush)
            elif rule == "edge":
                score = (flush, contact+b, size, a)
            else:
                score = (flush, size, contact, a)
            options.append((score, i, a, b))
        for _, i, a, b in sorted(options, reverse=True):
            path.append((x, y, a, b))
            if visit(edge[:y]+(x+a,)*b+edge[y+b:], counts[:i]+(counts[i]-1,)+counts[i+1:],
                     remaining-1, waste):
                return True
            path.pop()
            if visited >= budget:
                return False
        # Close the notch if no shape fits. Otherwise try a single unused cell.
        if options:
            advance, take = 1, 1
        else:
            advance, take = min(before, after)-x, width
        spare = advance*take
        return 0 < spare <= waste and visit(edge[:y]+(x+advance,)*take+edge[y+take:], counts,
                                           remaining, waste-spare)

    found = visit((0,)*rows, initial, sum(initial), slack)
    cuts.cache_clear()
    return path if found else None, visited
