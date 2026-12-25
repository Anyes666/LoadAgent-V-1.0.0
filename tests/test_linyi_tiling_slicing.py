"""Synthetic guillotine examples only. Verify each witness on a cell grid."""
import json
from random import Random

import pytest

from experiments.linyi_tiling.slicing import VERSION, solve


def _verify(shapes, length, width, **kwargs):
    result, stats = solve(shapes, length, width, **kwargs)
    assert stats["status"] == "FEASIBLE", stats
    assert len(result) == len(shapes)
    occupied = set()
    for sides, rect in zip(shapes, result):
        x, y, a, b = rect
        assert all(type(v) is int for v in rect)
        assert sorted(sides) == sorted((a, b))
        assert 0 <= x <= length - a and 0 <= y <= width - b
        for i in range(x, x + a):
            for j in range(y, y + b):
                assert (i, j) not in occupied
                occupied.add((i, j))
    assert len(occupied) == sum(a * b for a, b in shapes)
    assert stats["version"] == VERSION
    assert stats["nodes"] == stats["blocks"] + stats["residuals"] <= stats["limit"]
    assert 0 <= stats["candidates"] <= stats["candidate_limit"]
    assert json.loads(json.dumps(stats)) == stats
    return result, stats


@pytest.mark.parametrize("shapes, length, width", [
    ([], 3, 4),
    ([(4, 7)], 8, 5),
    ([(4, 3), (2, 3)], 5, 4),  # unequal edges leave 2 cells
    ([(2, 3), (3, 4)], 4, 5),
    ([(2, 3), (3, 2)] * 4, 8, 6),
    ([(1, 2), (2, 2), (3, 2), (2, 1), (3, 2)], 5, 4),
    ([(2, 2)] * 16, 8, 8),
])
def test_turns_gaps_repetitions_and_order(shapes, length, width):
    _verify(shapes, length, width)


def test_constructed_slices_with_internal_waste():
    # Three 20 x 25 panels, each split into rows then into two pieces.
    shapes = [(x, h) for heights, widths in [
        ([6, 6, 6, 7], [12, 8]), ([5] * 5, [11, 9]), ([4, 7, 7, 7], [12, 8])
    ] for h in heights for x in widths]
    shapes[0] = (11, 6)
    shapes[8] = (10, 5)
    shapes[2] = (11, 6)
    assert 60 * 25 - sum(a * b for a, b in shapes) == 17
    Random(11).shuffle(shapes)
    result = _verify(shapes, 60, 25, seed=17)
    assert solve(shapes, seed=17) == result


def test_small_random_cut_trees():
    rng = Random(932)
    for _ in range(24):
        length, width = rng.randint(5, 10), rng.randint(5, 9)
        items = [(length, width)]
        for _ in range(5):
            a, b = max(items, key=lambda p: max(p))
            items.remove((a, b))
            if b > a:
                a, b = b, a
            cut = rng.randrange(1, a)
            items.extend([(cut, b), (a - cut, b)])
        a, b = items[0]
        items[0] = (max(1, a - 1), b)
        rng.shuffle(items)
        _verify(items, length, width, limit=8192, seed=3)


@pytest.mark.parametrize("shapes, length, width, limit, reason", [
    ([(2, 3)], 5, 5, 0, "node_limit"),
    ([(2, 2)] * 2, 4, 2, 1, "node_limit"),
    ([(2, 2)] * 3, 3, 3, 10, "area_or_side"),
    ([(5, 1)], 4, 4, 10, "area_or_side"),
    ([(2, 2)] * 6, 5, 5, 100, "line_gap"),
    ([(3, 3)] * 2 + [(2, 1)], 5, 4, 100, "patterns_exhausted"),
])
def test_no_negative_certificate(shapes, length, width, limit, reason):
    result, stats = solve(shapes, length, width, limit)
    assert result is None
    assert stats["status"] == "UNKNOWN"
    assert stats["stop_reason"] == reason
    assert stats["nodes"] <= limit and stats["candidates"] <= stats["candidate_limit"]


def test_invalid_sides():
    with pytest.raises(ValueError):
        solve([(0, 1)])
    with pytest.raises(ValueError):
        solve([(3, 2.0)])


def test_non_slicing_pinwheel_is_unknown():
    # AAABB / AAABB / DDEBB / DDCCC / DDCCC is a valid 5 x 5 floor.
    # A straight cut would have to create a 5 x 1 or 5 x 2 strip, which
    # cannot have area 6k or 6k+1 with these pieces.
    result, stats = solve([(2, 3)] * 4 + [(1, 1)], 5, 5)
    assert result is None and stats["status"] == "UNKNOWN"


@pytest.mark.parametrize("budget, reason", [
    (128, "growth_node_limit"), (1024, "node_limit"), (8192, "candidate_limit"),
])
def test_budget_enforcement(budget, reason):
    # Two large panels cannot both fit. Smaller parts exercise both passes.
    pieces = [(31, 13)] * 2 + [(4, 7), (5, 6), (4, 5), (3, 6), (5, 5), (3, 8)] * 4
    pieces += [(3, 6)] * 6
    result, stats = solve(pieces, limit=budget)
    assert result is None and stats["status"] == "UNKNOWN"
    assert stats["stop_reason"] == reason
    assert stats["nodes"] == stats["blocks"] + stats["residuals"] <= budget
    assert stats["candidates"] <= stats["candidate_limit"] == 32 * budget
    if reason == "candidate_limit":
        assert stats["candidates"] == stats["candidate_limit"]
