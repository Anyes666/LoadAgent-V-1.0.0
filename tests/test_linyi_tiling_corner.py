"""Constructed integer boards only. No order or enterprise fixtures."""
import json
import shutil

import pytest

from experiments.linyi_tiling import corner


@pytest.fixture(scope="module")
def runner():
    if not shutil.which("javac") or not shutil.which("java"):
        pytest.skip("Corner 搜索需要 JDK 17")
    with corner.Runner() as worker:
        yield worker


def check(shapes, length, width, answer):
    placements, stats = answer
    assert stats["status"] == "FEASIBLE"
    assert 0 <= stats["nodes"] <= stats["limit"]
    assert stats["version"] == corner.VERSION
    assert json.loads(json.dumps(stats)) == stats
    assert len(placements) == len(shapes)
    for i, ((a, b), (x, y, dx, dy)) in enumerate(zip(shapes, placements)):
        assert all(type(v) is int for v in placements[i])
        assert (dx, dy) in {(a, b), (b, a)}
        assert 0 <= x <= length-dx and 0 <= y <= width-dy
        for u, v, du, dv in placements[:i]:
            assert x+dx <= u or u+du <= x or y+dy <= v or v+dv <= y


def test_pinwheel_and_gap(runner):
    # A straight cut of a full 5x5 board must split area 5 or 10 from
    # the rest. Neither is a subset sum of {6, 6, 6, 6, 1}.
    windmill = [(3, 2), (2, 3)] * 2
    for pieces in [windmill, windmill + [(1, 1)]]:
        check(pieces, 5, 5, runner.solve(pieces, 5, 5, 512))


def test_dense_board_replay(runner):
    # Synthetic 1499/1500 area, generated from Random(143).
    pieces = ([(3, 6)] + [(2, 12)]*2 + [(3, 15)] + [(4, 7)]*4 + [(7, 8)]*5
              + [(5, 11)] + [(6, 9)]*5 + [(5, 17)]*5 + [(5, 10)]*3 + [(3, 8)]*4)
    assert sum(a*b for a, b in pieces) == 1499
    first = runner.solve(pieces, limit=262144)
    check(pieces, 60, 25, first)
    # A different request in the same JVM must not change the seeded replay.
    runner.solve([(1, 2)], 1, 2, seed=-321)
    assert first == runner.solve(iter(pieces), limit=262144, seed=0)


def test_terminal_and_mask_edges(runner):
    check([], 1, 1, runner.solve([], 1, 1, 0))
    check([(2, 63)], 63, 2, runner.solve([(2, 63)], 63, 2, 1))
    check([(21, 63)]*3, 63, 63, runner.solve([(21, 63)]*3, 63, 63, 3))


@pytest.mark.parametrize("pieces,length,width,limit", [
    ([(1, 1)], 1, 1, 0),
    ([(1, 1)]*4, 2, 2, 3),
    ([(3, 3), (2, 2)], 4, 4, 128),
    ([(3, 3)], 2, 6, 128),
    ([(2, 2)]*2, 2, 2, 128),
    ([(2, 64)], 64, 2, 128),
])
def test_unsolved_is_unknown(runner, pieces, length, width, limit):
    plan, stats = runner.solve(pieces, length, width, limit, seed=-7)
    assert plan is None and stats["status"] == "UNKNOWN"
    assert 0 <= stats["nodes"] <= stats["limit"] == limit
    assert stats["seed"] == -7


def test_invalid_parameters_and_lifetime(runner):
    with pytest.raises(RuntimeError):
        corner.Runner().solve([])
    with pytest.raises(TypeError):
        runner.solve([], seed="0\n1")
    for pieces in [[(2.5, 1)], [(1, False)], [(-2, 3)]]:
        with pytest.raises(ValueError):
            runner.solve(pieces)
    with pytest.raises(ValueError):
        runner.solve([], limit=-1)
