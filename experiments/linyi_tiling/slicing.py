"""Bounded guillotine packing with integer coordinates and quarter turns.

Only a placement is a positive certificate. A failed search is always UNKNOWN,
including when every generated slicing pattern has been tried.
"""
from collections import Counter, defaultdict, deque
from functools import lru_cache
from random import Random


VERSION = "slicing-v1"
_WORK_PER_NODE = 32


def _key(a, b, stock):
    return (a, b, stock) if a <= b else (b, a, stock)


def _turns(a, b):
    return ((a, b),) if a == b else ((a, b), (b, a))


def _line_gaps(counts, length):
    """Lower bound unused units in any horizontal or vertical line segment."""
    reachable = 1
    mask = (1 << (length + 1)) - 1
    for (a, b), n in counts.items():
        for _ in range(n):
            reachable = (reachable | reachable << a | reachable << b) & mask
    return [i + 1 - (reachable & ((1 << (i + 1)) - 1)).bit_length()
            for i in range(length + 1)]


def solve(shapes, length=60, width=25, limit=297216, seed=0):
    """Return (placements or None, statistics) in input order.

    Each distinct stored block or visited residual box consumes one node.
    At most 32*limit candidate operations are allowed: a group inspection,
    a stock-pair test or a terminal lookup each costs one. No clock cutoffs.
    A small share of both budgets is reserved for completing strip patterns.
    On success each (x, y, dx, dy) uses the input floor axes.
    """
    if any(type(v) is not int for v in (length, width, limit, seed)):
        raise TypeError("length, width, limit and seed must be integers")
    if length <= 0 or width <= 0:
        raise ValueError("positive floor dimensions required")
    pieces = []
    for a, b in shapes:
        if type(a) is not int or type(b) is not int or min(a, b) <= 0:
            raise ValueError("positive integer rectangle sides required")
        pieces.append(tuple(sorted((a, b))))
    stats = dict(version=VERSION, limit=limit, seed=seed, status="UNKNOWN",
                 nodes=0, blocks=0, residuals=0, candidates=0,
                 candidate_limit=_WORK_PER_NODE * max(limit, 0))

    def finish(reason, answer=None):
        stats["stop_reason"] = reason
        if answer is not None:
            stats["status"] = "FEASIBLE"
        return answer, stats

    if not pieces:
        return finish("empty", [])
    if limit <= 0:
        return finish("node_limit")
    short, long = sorted((length, width))
    counts = Counter(pieces)
    slack = length * width - sum(a * b for a, b in pieces)
    if slack < 0 or any(a > short or b > long for a, b in counts):
        return finish("area_or_side")
    if len(counts) > limit:
        return finish("node_limit")
    # Restrict recursion and packed-integer size outside the intended domain.
    if len(pieces) > 128:
        return finish("piece_limit")

    # A guard bit per field permits one subtraction to check all type counts.
    kinds = sorted(counts)
    if seed:
        Random(seed).shuffle(kinds)
    bits = max(counts.values()).bit_length() + 1
    unit = {p: 1 << (i * bits) for i, p in enumerate(kinds)}
    stock = sum(unit[p] * counts[p] for p in kinds)
    guard = sum(unit.values()) << (bits - 1)
    capacity = stock + guard
    gaps = _line_gaps(counts, long) if long <= 2048 else None

    @lru_cache(maxsize=4096)
    def allowance(a, b):
        # Outside the block, the portions of the rows crossing it and the
        # portions of the columns crossing it are disjoint. On a row the
        # two outside pieces together have length length-dx. Allow all
        # inventory on each line: this can only underestimate wasted area.
        if gaps is None:
            return slack
        return slack - min(
            dy * gaps[length - dx] + dx * gaps[width - dy]
            for dx, dy in _turns(a, b) if dx <= length and dy <= width
        )

    # A block is its tight bounding box and inventory. A witness stores the
    # two parallel edge lengths, the first depth and the first inventory.
    # Distinct witnesses of a key are interchangeable under quarter turns.
    blocks = {}
    queue = deque()
    edges = defaultdict(dict)
    catalog = defaultdict(dict)
    candidates = residuals = 0
    work_limit = stats["candidate_limit"]

    def add(key, loss, witness):
        blocks[key] = witness
        queue.append((key, loss))
        a, b, inv = key
        for span, depth in _turns(a, b):
            catalog[span].setdefault((depth, loss), []).append(inv)

    if any(allowance(a, b) < 0 for a, b in kinds):
        return finish("line_gap")
    for (a, b), value in unit.items():
        add((a, b, value), 0, None)

    min_depth = min(a for a, b in kinds)

    def grow():
        """Pause at each checkpoint and resume on the same oriented pair."""
        nonlocal candidates
        while queue:
            (a, b, inv), loss = queue.popleft()
            for span, depth in _turns(a, b):
                # Insert before scanning so two copies can join each other.
                edges[span].setdefault((depth, loss), []).append(inv)
                for side, groups in edges.items():
                    shared = max(span, side)
                    room = (long if shared <= short else short) - depth
                    # Mismatched edges leave a rectangle beside the child
                    # whose edge is shorter. Never charge the larger depth.
                    base = loss + max(side - span, 0) * depth
                    deficit = max(span - side, 0)
                    if room < min_depth or base + deficit * min_depth > slack:
                        continue
                    for (other, waste), partners in groups.items():
                        if candidates >= work_cap:
                            yield "growth_candidate_limit", None
                        candidates += 1
                        extra = base + waste + deficit * other
                        if other > room or extra > slack:
                            continue
                        x, y = sorted((shared, depth + other))
                        if extra > allowance(x, y):
                            continue
                        for sub in partners:
                            if candidates >= work_cap:
                                yield "growth_candidate_limit", None
                            candidates += 1
                            total = inv + sub
                            if (capacity - total) & guard != guard:
                                continue
                            key = (x, y, total)
                            if key in blocks:
                                continue
                            add(key, extra, (span, depth, inv, side))
                            if total == stock:
                                yield "witness", key
                                return
                            if len(blocks) + residuals >= node_cap:
                                yield "growth_node_limit", None

    def complete(node_cap, work_cap):
        """Peel off known blocks on either axis; memoize residual boxes.

        Store each successful split with the *actual* first block dimensions
        and the reserved box of the remainder. Padding stays unoccupied.
        """
        failed = set()
        choices = {}

        def search(a, b, inv, free):
            nonlocal candidates, residuals
            box = _key(a, b, inv)
            if box in failed or len(blocks) + residuals >= node_cap or candidates >= work_cap:
                return None
            residuals += 1
            # Any known terminal witness must enclose at least this area.
            area = a * b - free
            for x in range(a, (area - 1) // b, -1):
                for y in range(b, (area - 1) // x, -1):
                    if candidates >= work_cap:
                        return None
                    candidates += 1
                    if _key(x, y, inv) in blocks:
                        return (x, y, inv)
            for span, end in _turns(a, b):
                if span not in choices:
                    choices[span] = sorted(
                        ((-d, loss + (span - side) * d, side, group)
                         for side, groups in catalog.items() if side <= span
                         for (d, loss), group in groups.items()
                         if loss + (span - side) * d <= slack)
                    )
                for neg_depth, loss, side, group in choices[span]:
                    if candidates >= work_cap or len(blocks) + residuals >= node_cap:
                        return None
                    candidates += 1
                    d = -neg_depth
                    if d >= end or loss > free:
                        continue
                    for sub in group:
                        if candidates >= work_cap or len(blocks) + residuals >= node_cap:
                            return None
                        candidates += 1
                        if sub == inv or (guard + inv - sub) & guard != guard:
                            continue
                        rest = search(span, end - d, inv - sub, free - loss)
                        if rest is not None:
                            return (span, side, d, sub, rest)
            failed.add(box)
            return None

        plan = search(length, width, stock, slack)
        del search  # release recursive closures and memo tables between passes
        return plan

    # Early passes avoid building a large library for easy strip instances.
    # The final growth pass reserves 1/8 of nodes and 1/4 of work for strips.
    answer = None
    reason = "node_limit"
    if len(pieces) == 1:
        answer = next(iter(blocks))
    else:
        frontier = grow()
        for size in (2048, 16384, 65536):
            if size * 4 > limit:
                break
            node_cap, work_cap = size, size * 24
            reason, answer = next(frontier, ("patterns_exhausted", None))
            if answer is not None or reason == "patterns_exhausted":
                break
            answer = complete(len(blocks) + residuals + size // 8, candidates + size * 8)
            if answer is not None:
                break
        if answer is None:
            node_cap, work_cap = limit - limit // 8, work_limit * 3 // 4
            if len(blocks) + residuals < node_cap:
                reason, answer = next(frontier, ("patterns_exhausted", None))
            else:
                reason = "growth_node_limit"
        frontier.close()
        if answer is None:
            answer = complete(limit, work_limit)
    stats.update(nodes=len(blocks) + residuals, blocks=len(blocks),
                 residuals=residuals, candidates=candidates)
    if answer is None:
        if stats["nodes"] >= limit:
            return finish("node_limit")
        if candidates >= work_limit:
            return finish("candidate_limit")
        return finish(reason)

    placed = defaultdict(list)

    def expand(x, y, dx, dy, inv):
        split = blocks[_key(dx, dy, inv)]
        if split is None:
            placed[inv].append((x, y, dx, dy))
            return
        first, d, sub, second = split
        if dx == max(first, second):
            expand(x, y, first, d, sub)
            expand(x, y + d, second, dy - d, inv - sub)
        else:
            expand(x, y, d, first, sub)
            expand(x + d, y, dx - d, second, inv - sub)

    def unpack(x, y, dx, dy, tree):
        if len(tree) == 3:
            a, b, inv = tree
            if a > dx or b > dy:
                a, b = b, a
            expand(x, y, a, b, inv)
            return
        span, side, d, sub, rest = tree
        if dx == span:
            expand(x, y, side, d, sub)
            unpack(x, y + d, dx, dy - d, rest)
        else:
            expand(x, y, d, side, sub)
            unpack(x + d, y, dx - d, dy, rest)

    unpack(0, 0, length, width, answer)
    del unpack, expand
    return finish("witness", [placed[unit[p]].pop() for p in pieces])
