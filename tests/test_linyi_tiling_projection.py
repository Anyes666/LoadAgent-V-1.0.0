"""Synthetic rectangles only. The oracle enumerates cell placements directly."""
from itertools import product
import json

import pytest

from experiments.linyi_tiling.projection import check


def _stocks(sides, area, start=0):
    """All multisets of total area at most the board area."""
    yield ()
    for i in range(start, len(sides)):
        a, b = sides[i]
        if a * b <= area:
            for tail in _stocks(sides, area - a * b, i):
                yield ((a, b),) + tail


def _fits(stock, length, width):
    # Unit squares may always be inserted last because total area was checked.
    options = []
    for a, b in sorted(stock, key=lambda s: -s[0] * s[1]):
        if a == b == 1:
            continue
        masks = []
        for dx, dy in sorted({(a, b), (b, a)}):
            for x, y in product(range(length - dx + 1), range(width - dy + 1)):
                masks.append(sum(1 << (i + j * length)
                                 for i in range(x, x + dx) for j in range(y, y + dy)))
        options.append(masks)

    def search(i, used):
        return i == len(options) or any(
            search(i + 1, used | mask) for mask in options[i] if not used & mask)

    return search(0, 0)


def _verify_color(result):
    # Independently evaluate each cell at every admissible translation.
    length, width = result["length"], result["width"]
    proof = result["proof"]
    p, q = proof["periods"]

    def color(i, period):
        if period == 1:
            return 1
        return period - 1 if i % period == 0 else -1

    def value(x, y, dx, dy):
        return sum(color(i, p) * color(j, q)
                   for i in range(x, x + dx) for j in range(y, y + dy))

    assert proof["target"] == value(0, 0, length, width)
    inventory = list(result["inventory"])
    if result["slack"]:
        inventory.append([1, 1, result["slack"]])
    possible = {0}
    for term, (a, b, n) in zip(proof["terms"], inventory, strict=True):
        values = {value(x, y, dx, dy) for dx, dy in {(a, b), (b, a)}
                  for x in range(length - dx + 1) for y in range(width - dy + 1)}
        assert term == {"count": n, "values": sorted(values)}
        for _ in range(n):
            possible = {previous + v for previous in possible for v in values}
    assert proof["target"] not in possible


@pytest.mark.parametrize("length,width,count", [
    (1, 1, 2), (2, 1, 4), (2, 2, 10), (1, 3, 7), (3, 2, 28),
    (3, 3, 79), (4, 3, 274),
])
def test_all_small_stocks(length, width, count):
    sides = [(a, b) for a in range(1, min(length, width) + 1)
             for b in range(a, max(length, width) + 1)]
    examined = 0
    for stock in _stocks(sides, length * width):
        examined += 1
        fits = _fits(stock, length, width)
        result = check(stock, length, width, limit=0.1)
        assert result["status"] in ("INFEASIBLE", "UNKNOWN")
        if fits:
            assert result["status"] == "UNKNOWN", result
            assert result["reason"] in ("empty", "relaxation_feasible"), result
        if result["reason"] == "color_sum":
            _verify_color(result)
    assert examined == count


def test_product_coloring_and_holes():
    for shapes, length, width in [([(3, 4), (6, 2)], 6, 4), ([(1, 5), (3, 3)], 5, 3)]:
        result = check(shapes, length, width, limit=0)
        assert result["status"] == "INFEASIBLE"
        assert result["reason"] == "color_sum"
        _verify_color(result)


def test_projection_excludes_an_instance_passing_product_dual_feasible_bounds():
    # Both sides divide the respective board sides in these orientations.
    # A normalized dual feasible function f thus satisfies f(dx/6) <= dx/6,
    # likewise for y. Any product bound here is at most 22/24.
    stock = [(1, 4), (3, 2), (6, 2)]
    assert not _fits(stock, 6, 4)
    assert check(stock, 6, 4, limit=0)["reason"] == "solver_disabled"
    result = check(stock, 6, 4)
    assert result["reason"] == "projection"
    assert result["status"] == result["solver_status"] == "INFEASIBLE"
    assert json.loads(json.dumps(result)) == check(list(reversed(stock)), 6, 4)


def test_boundaries_and_canonical_counts():
    assert check([(2, 2, 3)], 3, 3)["reason"] == "area"
    assert check([(1, 5)], 3, 3)["reason"] == "no_orientation"
    assert check([(2, 2, 2)], 3, 3)["reason"] == "line_gap"
    assert check([(1, 1)], 100, 100)["reason"] == "size_limit"
    assert check([(1, 1, 100)], 10, 10)["reason"] == "size_limit"
    result = check([(4, 1), (1, 4), (1, 4)], 4, 3)
    assert result == check({(1, 4): 3, (2, 2): 0}, 4, 3)
    assert result["reason"] == "relaxation_feasible"
    assert result["status"] == "UNKNOWN"
    assert check([(4, 1, 3)], 3, 4)["status"] == "UNKNOWN"


def test_default_board_and_solver_cutoff_are_never_proofs():
    # Six by five identical tiles form a known placement on the default floor.
    stock = [(10, 5, 30)]
    for limit in (1e-9, 0.1):
        result = check(stock, limit=limit)
        assert result == check(stock, limit=limit)
        assert result["status"] == "UNKNOWN"
        assert result["reason"] in ("solver_unknown", "relaxation_feasible")


@pytest.mark.parametrize("shapes", [[(0, 1)], [(1, 2, -1)], [(True, 2)], [(1.5, 2)]])
def test_bad_shapes(shapes):
    with pytest.raises((TypeError, ValueError)):
        check(shapes)


@pytest.mark.parametrize("args", [dict(length=0), dict(width=-1), dict(seed=-1),
                                  dict(limit=-1), dict(limit=float("nan"))])
def test_bad_parameters(args):
    with pytest.raises((TypeError, ValueError)):
        check([], **args)
