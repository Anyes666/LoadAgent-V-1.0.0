"""Minimal artificial packing example; no LoadAgent or private data.
Inspired by Tamke et al. https://arxiv.org/abs/2402.14868
Run: python3 loadagent_lit_counterexample.py
2 x 1 x 2 grid; A spans length 2 while B,C are unit cubes. Fixed orientations.
The toy allows bridging over multiple bottom boxes and checks only area coverage
and a binary do-not-stack-on-A rule. It is NOT an engineering safety validator.
"""
import itertools
import json


def check(bases, coverage=1.0, ban_load_on_A=True):
    widths = (2,) + (1,) * bases
    positions = [[(x, z) for x in range(3 - w) for z in range(2)] for w in widths]
    n = disjoint = 0
    layouts = []
    for placement in itertools.product(*positions):
        n += 1
        occupied = {(x + j, z): i for i, (x, z) in enumerate(placement)
                    for j in range(widths[i])}
        if len(occupied) != sum(widths):
            continue
        disjoint += 1
        for i, (x, z) in enumerate(placement):
            if z == 0:
                continue
            below = [occupied.get((x + j, z - 1)) for j in range(widths[i])]
            if ban_load_on_A and 0 in below:
                break
            if sum(object_id is not None for object_id in below) < coverage * widths[i]:
                break
        else:
            layouts.append(dict(zip("ABC", placement)))
    return dict(cubes=bases, required_support=coverage, no_load_on_A=ban_load_on_A,
                assignments=n, nonoverlapping=disjoint, valid=len(layouts), xz=layouts)


if __name__ == "__main__":
    cases = [check(0), check(1), check(2), check(1, 0.5), check(1, 1, False)]
    expected = [(2, 2, 1), (8, 4, 0), (32, 4, 2), (8, 4, 2), (8, 4, 2)]
    assert [(r["assignments"], r["nonoverlapping"], r["valid"]) for r in cases] == expected
    print(json.dumps(cases, indent=2))

