"""Compose exact rectangular blocks. Failure here never proves infeasibility."""
from collections import Counter, defaultdict, deque


def tile(shapes, length, width, limit):
    """Bounded dynamic programming over guillotine cuts, used for a full floor only.

    A key is (short side, long side, inventory). Each entry stores one split,
    as any other witness for the same rectangle and inventory is interchangeable.
    Both orientations are available at every join. No coordinates are supplied.
    """
    if limit <= 0 or not shapes or len(shapes) > 96 or sum(a*b for a, b in shapes) != length*width:
        return None, 0
    counts = Counter(tuple(sorted(p)) for p in shapes)
    # One field per shape. The low eight bits hold a count, the ninth is
    # a guard for testing all capacities with a single subtraction.
    unit = {p: 1 << (9*i) for i, p in enumerate(sorted(counts))}
    target = sum(unit[p]*n for p, n in counts.items())
    guard = sum(unit.values()) << 8
    capacity = target+guard
    shorter, longer = sorted((length, width))
    goal = (shorter, longer, target)

    def key(a, b, inventory):
        return (a, b, inventory) if a <= b else (b, a, inventory)

    blocks = {}
    todo = deque()
    edges = defaultdict(list)

    def add(rect, split):
        a, b, inv = rect
        blocks[rect] = split
        todo.append(rect)
        # As soon as the far strip already exists the full plan is known.
        for shared, depth in ((a, b), (b, a)):
            if shared not in (shorter, longer):
                continue
            end = longer if shared == shorter else shorter
            if depth < end and key(shared, end-depth, target-inv) in blocks:
                blocks[goal] = (shared, depth, inv)
                return

    def expand(x, y, a, b, inv):
        split = blocks[key(a, b, inv)]
        if split is None:
            placed[key(a, b, inv)].append((x, y, a, b))
            return
        shared, part, sub = split
        if a == shared:
            expand(x, y, a, part, sub)
            expand(x, y+part, a, b-part, inv-sub)
        else:
            expand(x, y, part, b, sub)
            expand(x+part, y, a-part, b, inv-sub)

    for (a, b), value in unit.items():
        if len(blocks) >= limit or (len(blocks)+2 > limit and len(shapes) > 1):
            return None, len(blocks)
        add((a, b, value), None)
        if goal in blocks:
            break
    pairs = 0
    while todo and goal not in blocks and len(blocks) < limit:
        a, b, value = todo.popleft()
        for shared, depth in ((a, b), (b, a)) if a != b else ((a, b),):
            same = edges[shared]
            same.append((depth, value))
            max_depth = (longer if shared <= shorter else shorter)-depth
            for other, inv in same:
                pairs += 1
                if pairs > 64*limit:
                    return None, len(blocks)
                if other > max_depth:
                    continue
                new = value+inv
                if (capacity-new) & guard != guard:
                    continue
                rect = key(shared, depth+other, new)
                if rect in blocks:
                    continue
                if len(blocks)+2 > limit:
                    return None, len(blocks)
                add(rect, (shared, depth, value))
                if goal in blocks:
                    break
            if goal in blocks:
                break
    if goal not in blocks:
        return None, len(blocks)
    placed = defaultdict(list)
    expand(0, 0, length, width, target)
    return [placed[key(a, b, unit[tuple(sorted((a, b)))])].pop() for a, b in shapes], len(blocks)
