"""Synthetic geometry only. No dispatch, solver, archive or clock inputs."""
import json
from collections import Counter
from fractions import Fraction
from itertools import product
from math import ceil

import pytest

from experiments.linyi_frontier.geometry import Geometry, _axes
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle


def _geometry(vehicle, kinds, orders):
    return Geometry(Case(Vehicle(*vehicle), 1, kinds, orders, {}))


def _audit(g, group):
    proof = json.loads(json.dumps(g.reason(group)))
    assert proof["lower"] == g.lower(group)
    assert sum(t["demand"] for t in proof["terms"]) == proof["numerator"]
    if proof["denominator"]:
        assert ceil(Fraction(proof["numerator"], proof["denominator"])) == proof["lower"]
    else:
        assert proof["method"] == "DIMENSION" and proof["lower"] == 10**9
    if proof["method"] == "DFF":
        u, v = proof["axes"]
        assert u["capacity"]*v["capacity"] == proof["denominator"]
        for t in proof["terms"]:
            costs = []
            for x, y, f, h in t["rotations"]:
                for size, axis, side, actual in zip(proof["vehicle"][:2], (u, v), (x, y), (f, h)):
                    k = axis["parameter"]
                    if axis["family"] == "round":
                        z = Fraction((k+1)*side, size)
                        assert axis["capacity"] == k*size
                        expected = k*side if z.denominator == 1 else int(z)*size
                    else:
                        assert axis["family"] in ("identity", "threshold")
                        assert axis["capacity"] == size
                        expected = side if k <= side <= size-k else size*int(side > size-k)
                    assert actual == expected
                costs.append(f*h)
            assert t["demand"] == min(costs)*t["columns"]
    return proof


def test_better_than_area_and_half_side_tests():
    # Five 4x4 columns occupy only 80% and no side exceeds half the bin.
    # The k=2 transform charges at least 1/4 of the floor per column.
    g = _geometry((10, 10, 2, 100), {1: Kind(4, 4, 1, 1, 0, 0)}, {i: {1: 1} for i in range(13)})
    for n in range(14):
        proof = _audit(g, tuple(range(n)))
        assert proof["lower"] == (n+3)//4
        if n in (5, 9, 13):
            assert proof["method"] == "DFF"


def test_rotation_stacking_thresholds_pooling_and_oversize():
    # The footprint must turn. Exactly enough bearing and height for two.
    kinds = {1: Kind(3, 8, 2, 24, 0, 100000), 2: Kind(3, 8, 2, 24, 0, 99999),
             3: Kind(3, 8, 3, 24, 0, 100000), 4: Kind(8, 3, 5, 1, 0, 0),
             5: Kind(4, 4, 1, 1, 0, 0), 6: Kind(1, 1, 1, 80, 0, 0)}
    orders = {1: {1: 1}, 2: {1: 1}, 3: {1: 1}, 4: {2: 2}, 5: {3: 2}, 6: {4: 1},
              7: {5: 1}, 8: {6: 2}, 9: {2: 1}}
    g = _geometry((8, 3, 4, 100), kinds, orders)
    assert _audit(g, ())["lower"] == 0
    assert _audit(g, (2, 1))["lower"] == 1
    for group in ((1, 2, 3), (4,), (5,), (1, 9), (8,)):
        assert _audit(g, group)["lower"] == 2
    assert _audit(g, (8,))["method"] == "MASS"
    for group in ((1, 6), (7,)):
        assert _audit(g, group)["denominator"] == 0
    with pytest.raises(ValueError, match="duplicate"):
        g.lower((1, 1))


def test_every_axis_map_respects_all_small_integer_partitions():
    for size in range(1, 26):
        for axis in _axes(size, range(1, size+1)):
            best = [0]
            for total in range(1, size+1):
                best.append(max(best[total-x]+axis.weights[x] for x in range(1, total+1)))
            assert max(best) <= axis.capacity


def _floor_plans(length, width, shapes):
    """Enumerate all independent cell masks, ignoring transformations entirely."""
    masks = {}
    for k, (a, b) in shapes.items():
        masks[k] = {
            sum(1 << ((x+i)*width+y+j) for i in range(dx) for j in range(dy))
            for dx, dy in {(a, b), (b, a)}
            for x in range(length-dx+1) for y in range(width-dy+1)
        }
    plans = {()}
    states = {(0, ())}
    for _ in range(4):
        states = {(used | m, (*seq, k)) for used, seq in states
                  for k, placements in masks.items() if not seq or k >= seq[-1]
                  for m in placements if not used & m}
        plans.update(seq for _, seq in states)
    return plans


@pytest.mark.parametrize("length,width", [(2, 3), (3, 3), (4, 3)])
def test_all_small_feasible_one_and_two_truck_plans(length, width):
    shapes = dict(enumerate(((a, b) for a in range(1, min(length, width)+1)
                            for b in range(a, max(length, width)+1)), 1))
    single = _floor_plans(length, width, shapes)
    double = {tuple(sorted(a+b)) for a in single for b in single if len(a)+len(b) <= 5}
    kinds = {k: Kind(a, b, 1, 1, 0, 100000 if k % 2 else 0) for k, (a, b) in shapes.items()}
    orders = {100*k+i: {k: 1} for k in kinds for i in range(10)}
    g = _geometry((length, width, 2, 100), kinds, orders)
    for seq in double:
        for partial in (0, 1):
            # Fill stackable columns, optionally leaving one singleton per type.
            group = tuple(100*k+i for k, n in Counter(seq).items()
                          for i in range(2*n-partial if k % 2 else n))
            assert g.lower(group) <= (1 if seq in single else 2)


@pytest.mark.parametrize("unit", [1, 10**21])
def test_packed_comparison_matches_scalar_products_for_a_hundred_types(unit):
    length, width = 47*unit, 37*unit
    kinds = {k: Kind((20+k%17)*unit, (13+11*k%23)*unit, 1, 1, 0, 0) for k in range(1, 101)}
    orders = {k: {k: 1+k%4} for k in kinds}
    g = _geometry((length, width, 1, 1000), kinds, orders)
    sides = {d for spec in kinds.values() for d in spec[:2]}
    for step in (1, 3, 7, 11, 29):
        group = tuple(range(1, 101, step))
        best = 0
        for u, v in product(_axes(length, sides), _axes(width, sides)):
            total = 0
            for k in group:
                a, b = kinds[k][:2]
                total += orders[k][k]*min(u.weights[a]*v.weights[b], u.weights[b]*v.weights[a])
            best = max(best, ceil(Fraction(total, u.capacity*v.capacity)))
        assert _audit(g, group)["lower"] == best
